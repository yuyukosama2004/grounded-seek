from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.config import Settings
from app.providers.base import MockSearchProvider
from app.readers.http_reader import ReaderError
from app.schemas import PageDocument, SearchAnswerRequest, SearchHit
from app.service import (
    INVALID_QUERY_WARNING,
    InsufficientEvidenceError,
    ResearchService,
    _limit_total_content,
    _prioritize_allowed_domains,
    citation_warnings,
)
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
    assert response.warnings == [
        INVALID_QUERY_WARNING,
        "Evidence comes from a single source; treat the conclusion as provisional.",
    ]


@pytest.mark.asyncio
async def test_research_service_preserves_reader_failure_details(tmp_path: Path) -> None:
    class FailingReader:
        async def fetch(self, hit: SearchHit) -> PageDocument:
            raise ReaderError("response is not an HTML document")

    hit = SearchHit(
        source_id="source-1",
        title="GroundedSeek overview",
        url="https://example.com/grounded-seek",
        provider="mock",
    )
    settings = Settings(database_path=tmp_path / "grounded_seek.db")
    service = ResearchService(
        settings=settings,
        provider=MockSearchProvider([hit]),
        reader=FailingReader(),
        repository=SqliteRepository(settings.database_path),
        ollama=FakeOllama(),
    )

    with pytest.raises(InsufficientEvidenceError, match="response is not an HTML document"):
        request = SearchAnswerRequest(question="GroundedSeek 如何联网研究？", use_web=True)
        await service.answer(request)


def test_allowed_domains_are_prioritized_without_altering_search_syntax() -> None:
    other = SearchHit(
        source_id="other",
        title="Other",
        url="https://example.com/page",
        provider="mock",
    )
    official = SearchHit(
        source_id="official",
        title="Official",
        url="https://docs.example.org/page",
        provider="mock",
    )

    hits = _prioritize_allowed_domains([other, official], ["example.org"])

    assert [hit.source_id for hit in hits] == ["official", "other"]


def test_total_content_budget_truncates_later_documents() -> None:
    now = datetime.now(UTC)
    documents = [
        PageDocument(
            document_id="first",
            source_id="first",
            title="First",
            url="https://example.com/first",
            canonical_url="https://example.com/first",
            content="abcdefgh",
            fetched_at=now,
            content_hash="first",
        ),
        PageDocument(
            document_id="second",
            source_id="second",
            title="Second",
            url="https://example.com/second",
            canonical_url="https://example.com/second",
            content="ijklmnop",
            fetched_at=now,
            content_hash="second",
        ),
    ]

    limited = _limit_total_content(documents, 10)

    assert [document.content for document in limited] == ["abcdefgh", "ij"]
    assert sum(len(document.content) for document in limited) == 10


def test_citation_warnings_report_unknown_source_ids() -> None:
    class Item:
        source_id = "source-1"

    assert citation_warnings("Answer [source-1] [unknown]", [Item()]) == [
        "Answer cited unknown source IDs: unknown."
    ]
