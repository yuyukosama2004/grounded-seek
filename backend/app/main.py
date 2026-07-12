from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel

from app.config import get_settings
from app.ollama import OllamaClient
from app.providers.searxng import SearXNGProvider
from app.readers.http_reader import HttpReader
from app.schemas import SearchAnswerRequest, SearchAnswerResponse
from app.service import ResearchError, ResearchService
from app.storage import SqliteRepository


class HealthResponse(BaseModel):
    status: Literal["ok"]
    version: str


app = FastAPI(title="GroundedSeek API", version="0.1.0")


def get_research_service() -> ResearchService:
    settings = get_settings()
    return ResearchService(
        settings=settings,
        provider=SearXNGProvider(settings.searxng_base_url),
        reader=HttpReader(
            timeout=settings.fetch_timeout_seconds,
            max_response_bytes=settings.max_response_bytes,
            max_page_chars=settings.max_page_chars,
            trusted_proxy_fake_ip_cidr=settings.trusted_proxy_fake_ip_cidr or None,
        ),
        repository=SqliteRepository(settings.database_path),
        ollama=OllamaClient(settings.ollama_base_url, settings.ollama_chat_model),
    )


@app.get("/health", response_model=HealthResponse, tags=["system"])
async def health() -> HealthResponse:
    return HealthResponse(status="ok", version=app.version)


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
