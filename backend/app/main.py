import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import lru_cache
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.config import get_settings
from app.ollama import OllamaClient
from app.providers.searxng import SearXNGProvider
from app.readers.github_reader import GithubReader
from app.readers.http_reader import HttpReader
from app.readers.pdf_reader import PdfReader
from app.readers.playwright_reader import PlaywrightReader
from app.readers.router import ReaderRouter
from app.runs import RunManager, RunQueueFullError
from app.schemas import (
    RunCreatedResponse,
    RunEvent,
    RunStatusResponse,
    RuntimeSettingsResponse,
    SearchAnswerRequest,
    SearchAnswerResponse,
)
from app.service import ResearchError, ResearchService
from app.storage import SqliteRepository


class HealthResponse(BaseModel):
    status: Literal["ok"]
    version: str


@lru_cache
def get_research_service() -> ResearchService:
    settings = get_settings()
    return ResearchService(
        settings=settings,
        provider=SearXNGProvider(settings.searxng_base_url),
        reader=ReaderRouter(
            HttpReader(
                timeout=settings.fetch_timeout_seconds,
                max_response_bytes=settings.max_response_bytes,
                max_page_chars=settings.max_page_chars,
                trusted_proxy_fake_ip_cidr=settings.trusted_proxy_fake_ip_cidr or None,
            ),
            PdfReader(
                timeout=settings.fetch_timeout_seconds,
                max_response_bytes=settings.max_response_bytes,
                max_page_chars=settings.max_page_chars,
                max_pdf_pages=settings.max_pdf_pages,
            ),
            GithubReader(timeout=settings.fetch_timeout_seconds),
            PlaywrightReader(
                timeout=settings.fetch_timeout_seconds,
                max_page_chars=settings.max_page_chars,
            )
            if settings.enable_playwright
            else None,
        ),
        repository=SqliteRepository(settings.database_path),
        ollama=OllamaClient(settings.ollama_base_url, settings.ollama_chat_model),
    )


@lru_cache
def get_run_manager() -> RunManager:
    service = get_research_service()
    return RunManager(service, service.repository, service.settings)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    await get_run_manager().startup()
    yield


app = FastAPI(title="GroundedSeek API", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)


@app.get("/health", response_model=HealthResponse, tags=["system"])
async def health() -> HealthResponse:
    return HealthResponse(status="ok", version=app.version)


@app.get("/api/v1/settings", response_model=RuntimeSettingsResponse, tags=["system"])
async def runtime_settings() -> RuntimeSettingsResponse:
    settings = get_settings()
    return RuntimeSettingsResponse(
        search_provider="SearXNG",
        ollama_chat_model=settings.ollama_chat_model,
        ollama_embedding_model=settings.ollama_embedding_model,
        enable_embeddings=settings.enable_embeddings,
        enable_playwright=settings.enable_playwright,
    )


@app.post("/api/v1/search-answer", response_model=SearchAnswerResponse, tags=["research"])
async def search_answer(
    request: SearchAnswerRequest,
    service: Annotated[ResearchService, Depends(get_research_service)],
) -> SearchAnswerResponse:
    try:
        return await service.answer(request)
    except ResearchError as exc:
        detail = {"code": exc.code, "message": str(exc)}
        raise HTTPException(status_code=503, detail=detail) from exc


@app.post("/api/v1/runs", response_model=RunCreatedResponse, status_code=202, tags=["research"])
async def create_run(
    request: SearchAnswerRequest,
    manager: Annotated[RunManager, Depends(get_run_manager)],
) -> RunCreatedResponse:
    try:
        run_id = await manager.create(request)
    except RunQueueFullError as exc:
        raise HTTPException(status_code=429, detail={"code": "RUN_QUEUE_FULL"}) from exc
    return RunCreatedResponse(run_id=run_id, status="queued")


@app.get("/api/v1/runs/{run_id}", response_model=RunStatusResponse, tags=["research"])
async def get_run(
    run_id: str,
    manager: Annotated[RunManager, Depends(get_run_manager)],
) -> RunStatusResponse:
    run = await manager.repository.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail={"code": "RUN_NOT_FOUND"})
    return run


@app.post("/api/v1/runs/{run_id}/cancel", response_model=RunStatusResponse, tags=["research"])
async def cancel_run(
    run_id: str,
    manager: Annotated[RunManager, Depends(get_run_manager)],
) -> RunStatusResponse:
    run = await manager.repository.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail={"code": "RUN_NOT_FOUND"})
    if not await manager.cancel(run_id):
        raise HTTPException(status_code=409, detail={"code": "RUN_NOT_CANCELLABLE"})
    return RunStatusResponse(run_id=run_id, status="cancelling")


@app.get("/api/v1/runs/{run_id}/events", tags=["research"])
async def run_events(
    run_id: str,
    manager: Annotated[RunManager, Depends(get_run_manager)],
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
) -> Response:
    if await manager.repository.get_run(run_id) is None:
        raise HTTPException(status_code=404, detail={"code": "RUN_NOT_FOUND"})
    try:
        after_sequence = int(last_event_id or 0)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"code": "INVALID_LAST_EVENT_ID"}) from exc
    if after_sequence < 0:
        raise HTTPException(status_code=400, detail={"code": "INVALID_LAST_EVENT_ID"})
    return StreamingResponse(
        _event_stream(manager, run_id, after_sequence),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def _event_stream(
    manager: RunManager,
    run_id: str,
    after_sequence: int,
) -> AsyncIterator[str]:
    terminal_statuses = {"completed", "failed", "cancelled"}
    while True:
        events = await manager.repository.list_events(run_id, after_sequence)
        for event in events:
            after_sequence = event.sequence
            yield _format_sse_event(event)
        run = await manager.repository.get_run(run_id)
        if run is None or run.status in terminal_statuses:
            return
        yield ": heartbeat\n\n"
        await asyncio.sleep(15)


def _format_sse_event(event: RunEvent) -> str:
    data = json.dumps(event.data, ensure_ascii=False, separators=(",", ":"))
    return f"id: {event.sequence}\nevent: {event.event}\ndata: {data}\n\n"
