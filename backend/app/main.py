import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import lru_cache
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel

from app.artifacts import truncate_artifact
from app.config import Settings, get_settings
from app.exports import artifact_json, artifact_markdown
from app.ollama import OllamaClient
from app.providers.searxng import SearXNGProvider
from app.readers.github_reader import GithubReader
from app.readers.http_reader import HttpReader
from app.readers.pdf_reader import PdfReader
from app.readers.playwright_reader import PlaywrightReader
from app.readers.router import ReaderRouter
from app.runs import RunManager, RunQueueFullError
from app.schemas import (
    CapabilitiesResponse,
    CapabilityLimits,
    ErrorResponse,
    ProjectCreateRequest,
    ProjectResponse,
    PublicError,
    ResearchArtifact,
    RunCreatedResponse,
    RunEvent,
    RunHistoryItem,
    RunRequest,
    RunStatusResponse,
    RuntimeSettingsResponse,
    SearchAnswerRequest,
    SearchAnswerResponse,
)
from app.service import ResearchError, ResearchService
from app.storage import ProjectNotFoundError, SqliteRepository


class HealthResponse(BaseModel):
    status: Literal["ok"]
    version: str


class PublicApiError(HTTPException):
    def __init__(
        self, status_code: int, code: str, message: str, *, retryable: bool = False
    ) -> None:
        super().__init__(status_code=status_code, detail=ErrorResponse(
            error=PublicError(code=code, message=message, retryable=retryable)
        ).model_dump())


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
    allow_origin_regex=r"http://(127\.0\.0\.1|localhost):\d+",
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)


@app.exception_handler(PublicApiError)
async def public_api_error(_: Request, exc: PublicApiError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content=exc.detail)


@app.exception_handler(RequestValidationError)
async def request_validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(
        status_code=422,
        content=ErrorResponse(
            error=PublicError(
                code="INVALID_REQUEST",
                message="The request did not match the required schema.",
                retryable=False,
            )
        ).model_dump(),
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


@app.get("/api/v1/capabilities", response_model=CapabilitiesResponse, tags=["system"])
async def capabilities() -> CapabilitiesResponse:
    settings = get_settings()
    return _capabilities_response(settings)


@app.post("/api/v1/search-answer", response_model=SearchAnswerResponse, tags=["research"])
async def search_answer(
    request: SearchAnswerRequest,
    service: Annotated[ResearchService, Depends(get_research_service)],
) -> SearchAnswerResponse:
    try:
        return await service.answer(request)
    except ResearchError as exc:
        raise PublicApiError(503, exc.code, str(exc), retryable=True) from exc


@app.post("/api/v1/runs", response_model=RunCreatedResponse, status_code=202, tags=["research"])
async def create_run(
    request: RunRequest,
    manager: Annotated[RunManager, Depends(get_run_manager)],
) -> RunCreatedResponse:
    try:
        run_id = await manager.create(request)
    except RunQueueFullError as exc:
        raise PublicApiError(
            429,
            "RUN_QUEUE_FULL",
            "The run queue is full.",
            retryable=True,
        ) from exc
    except ProjectNotFoundError as exc:
        raise PublicApiError(
            404, "PROJECT_NOT_FOUND", "The research project does not exist."
        ) from exc
    return RunCreatedResponse(run_id=run_id, status="queued")


@app.post("/api/v1/projects", response_model=ProjectResponse, status_code=201, tags=["projects"])
async def create_project(
    request: ProjectCreateRequest,
    manager: Annotated[RunManager, Depends(get_run_manager)],
) -> ProjectResponse:
    return await manager.repository.create_project(request)


@app.get("/api/v1/projects", response_model=list[ProjectResponse], tags=["projects"])
async def list_projects(
    manager: Annotated[RunManager, Depends(get_run_manager)],
) -> list[ProjectResponse]:
    return await manager.repository.list_projects()


@app.get("/api/v1/projects/{project_id}", response_model=ProjectResponse, tags=["projects"])
async def get_project(
    project_id: str,
    manager: Annotated[RunManager, Depends(get_run_manager)],
) -> ProjectResponse:
    project = await manager.repository.get_project(project_id)
    if project is None:
        raise PublicApiError(404, "PROJECT_NOT_FOUND", "The research project does not exist.")
    return project


@app.get(
    "/api/v1/projects/{project_id}/runs",
    response_model=list[RunHistoryItem],
    tags=["projects"],
)
async def list_project_runs(
    project_id: str,
    manager: Annotated[RunManager, Depends(get_run_manager)],
) -> list[RunHistoryItem]:
    if await manager.repository.get_project(project_id) is None:
        raise PublicApiError(404, "PROJECT_NOT_FOUND", "The research project does not exist.")
    return await manager.repository.list_runs(project_id)


@app.get("/api/v1/runs", response_model=list[RunHistoryItem], tags=["research"])
async def list_runs(
    manager: Annotated[RunManager, Depends(get_run_manager)],
    project_id: str | None = None,
) -> list[RunHistoryItem]:
    return await manager.repository.list_runs(project_id)


@app.get("/api/v1/runs/{run_id}", response_model=RunStatusResponse, tags=["research"])
async def get_run(
    run_id: str,
    manager: Annotated[RunManager, Depends(get_run_manager)],
) -> RunStatusResponse:
    run = await manager.repository.get_run(run_id)
    if run is None:
        raise PublicApiError(404, "RUN_NOT_FOUND", "The research run does not exist.")
    events = await manager.repository.list_events(run_id)
    current_step = next(
        (
            str(event.data["node"])
            for event in reversed(events)
            if event.event == "run.step" and "node" in event.data
        ),
        None,
    )
    return run.model_copy(
        update={
            "current_step": current_step,
            "latest_event_sequence": events[-1].sequence if events else 0,
        }
    )


@app.get("/api/v1/runs/{run_id}/result", response_model=ResearchArtifact, tags=["research"])
async def get_run_result(
    run_id: str,
    manager: Annotated[RunManager, Depends(get_run_manager)],
    include_evidence: bool = True,
    max_evidence_items: int = Query(default=12, ge=0, le=50),
    max_quote_chars: int = Query(default=1_000, ge=0, le=4_000),
) -> ResearchArtifact:
    artifact = await manager.repository.get_research_artifact(run_id)
    if artifact is None:
        raise PublicApiError(404, "RUN_NOT_FOUND", "The research run does not exist.")
    return truncate_artifact(
        artifact,
        include_evidence=include_evidence,
        max_evidence_items=max_evidence_items,
        max_quote_chars=max_quote_chars,
    )


@app.get("/api/v1/runs/{run_id}/export", tags=["research"])
async def export_run(
    run_id: str,
    manager: Annotated[RunManager, Depends(get_run_manager)],
    format: Literal["json", "markdown"] = "json",
) -> Response:
    artifact = await manager.repository.get_research_artifact(run_id)
    if artifact is None:
        raise PublicApiError(404, "RUN_NOT_FOUND", "The research run does not exist.")
    if format == "markdown":
        return PlainTextResponse(
            artifact_markdown(artifact),
            media_type="text/markdown",
            headers={"Content-Disposition": f'attachment; filename="{run_id}.md"'},
        )
    return Response(
        artifact_json(artifact),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{run_id}.json"'},
    )


@app.post("/api/v1/runs/{run_id}/cancel", response_model=RunStatusResponse, tags=["research"])
async def cancel_run(
    run_id: str,
    manager: Annotated[RunManager, Depends(get_run_manager)],
) -> RunStatusResponse:
    run = await manager.repository.get_run(run_id)
    if run is None:
        raise PublicApiError(404, "RUN_NOT_FOUND", "The research run does not exist.")
    if not await manager.cancel(run_id):
        raise PublicApiError(
            409,
            "RUN_NOT_CANCELLABLE",
            "The research run can no longer be cancelled.",
        )
    return RunStatusResponse(run_id=run_id, status="cancelling")


@app.get("/api/v1/runs/{run_id}/events", tags=["research"])
async def run_events(
    run_id: str,
    manager: Annotated[RunManager, Depends(get_run_manager)],
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
) -> Response:
    if await manager.repository.get_run(run_id) is None:
        raise PublicApiError(404, "RUN_NOT_FOUND", "The research run does not exist.")
    try:
        after_sequence = int(last_event_id or 0)
    except ValueError as exc:
        raise PublicApiError(
            400,
            "INVALID_LAST_EVENT_ID",
            "Last-Event-ID must be a non-negative integer.",
        ) from exc
    if after_sequence < 0:
        raise PublicApiError(
            400,
            "INVALID_LAST_EVENT_ID",
            "Last-Event-ID must be a non-negative integer.",
        )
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


def _capabilities_response(settings: Settings) -> CapabilitiesResponse:
    readers = ["http", "pdf", "github"]
    if settings.enable_playwright:
        readers.append("playwright")
    return CapabilitiesResponse(
        research_modes=["standard"],
        providers=["searxng"],
        readers=readers,
        limits=CapabilityLimits(
            max_search_rounds=settings.max_search_rounds,
            max_total_queries=settings.max_total_queries,
            max_search_results_per_query=settings.max_search_results_per_query,
            max_fetch_pages=settings.max_fetch_pages,
            max_total_content_chars=settings.max_total_content_chars,
            max_active_runs=settings.max_active_runs,
            max_queued_runs=settings.max_queued_runs,
        ),
        enable_embeddings=settings.enable_embeddings,
        enable_playwright=settings.enable_playwright,
    )
