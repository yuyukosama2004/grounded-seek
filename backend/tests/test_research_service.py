from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.config import Settings
from app.providers.base import MockSearchProvider
from app.schemas import PageDocument, SearchAnswerRequest, SearchHit
from app.service import INVALID_QUERY_WARNING, ResearchService
from app.storage import SqliteRepository


class FakeReader:
    async def fetch(self, hit: SearchHit) -> PageDocument:
        content = "GroundedSeek 使用 SearXNG 搜索静态网页，并基于证据回答用户问题。"
        return PageDocument(
            document_id="document-1",
            source_id=hit.source_id,
            title=hit.title,
            url=hit.url,
            canonical_url=hit.url,
            content=content,
            fetched_at=datetime.now(UTC),
            content_hash="content-hash",
        )


class FakeOllama:
    async def generate_query(self, question: str) -> str:
        return "GroundedSeek 联网研究"

    async def generate_answer(self, question: str, evidence: list[object]) -> str:
        assert evidence
        return "GroundedSeek 使用静态网页证据回答问题。[S1]"


@pytest.mark.asyncio
async def test_research_service_runs_the_static_web_vertical_slice(tmp_path: Path) -> None:
    hit = SearchHit(
        source_id="source-1",
        title="GroundedSeek overview",
        url="https://example.com/grounded-seek",
        provider="mock",
    )
    provider = MockSearchProvider([hit])
    settings = Settings(database_path=tmp_path / "grounded_seek.db")
    service = ResearchService(
        settings=settings,
        provider=provider,
        reader=FakeReader(),
        repository=SqliteRepository(settings.database_path),
        ollama=FakeOllama(),
    )
    request = SearchAnswerRequest(question="GroundedSeek 如何联网研究？", use_web=True)

    first_response = await service.answer(request)
    second_response = await service.answer(request)

    assert first_response.answer.endswith("[S1]")
    assert first_response.sources[0].url == hit.url
    assert second_response.status == "completed"
    assert provider.queries == ["GroundedSeek 联网研究"]


@pytest.mark.asyncio
async def test_research_service_falls_back_from_an_invalid_generated_query(tmp_path: Path) -> None:
    class InvalidQueryOllama(FakeOllama):
        async def generate_query(self, question: str) -> str:
            return "Search for ????"

    hit = SearchHit(
        source_id="source-1",
        title="GroundedSeek overview",
        url="https://example.com/grounded-seek",
        provider="mock",
    )
    provider = MockSearchProvider([hit])
    settings = Settings(database_path=tmp_path / "grounded_seek.db")
    service = ResearchService(
        settings=settings,
        provider=provider,
        reader=FakeReader(),
        repository=SqliteRepository(settings.database_path),
        ollama=InvalidQueryOllama(),
    )
    request = SearchAnswerRequest(question="GroundedSeek 如何联网研究？", use_web=True)

    response = await service.answer(request)

    assert provider.queries == [request.question]
    assert response.warnings == [INVALID_QUERY_WARNING]
