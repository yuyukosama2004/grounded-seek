from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.schemas import Evidence, PageDocument, SearchHit
from app.storage import SqliteRepository


@pytest.mark.asyncio
async def test_search_cache_round_trip(tmp_path: Path) -> None:
    repository = SqliteRepository(tmp_path / "grounded_seek.db")
    hits = [
        SearchHit(
            source_id="source-1",
            title="Title",
            url="https://example.com/article",
            provider="mock",
        )
    ]

    await repository.initialize()
    await repository.put_search_cache("test query", hits, ttl_seconds=60)

    assert await repository.get_search_cache("test query") == hits


@pytest.mark.asyncio
async def test_page_cache_returns_recent_document(tmp_path: Path) -> None:
    repository = SqliteRepository(tmp_path / "cache.db")
    await repository.initialize()
    document = PageDocument(
        document_id="document-1",
        source_id="source-1",
        title="Title",
        url="https://example.com/page",
        canonical_url="https://example.com/page",
        content="cached content",
        fetched_at=datetime.now(UTC),
        content_hash="hash",
    )
    await repository.save_document(document)

    assert await repository.get_cached_document("source-1", ttl_seconds=60) == document


@pytest.mark.asyncio
async def test_run_status_includes_source_cards_and_citation_previews(tmp_path: Path) -> None:
    repository = SqliteRepository(tmp_path / "runs.db")
    document = PageDocument(
        document_id="document-1",
        source_id="source-1",
        title="Title",
        url="https://example.com/page",
        canonical_url="https://example.com/page",
        content="citation text",
        fetched_at=datetime.now(UTC),
        content_hash="hash",
    )
    await repository.initialize()
    await repository.create_run("run-1", "question")
    await repository.save_document(document)
    await repository.save_evidence(
        "run-1",
        [
            Evidence(
                evidence_id="E1",
                document_id=document.document_id,
                source_id=document.source_id,
                title=document.title,
                url=document.url,
                quote="citation text",
                chunk_index=0,
                relevance_score=1.0,
            )
        ],
    )

    run = await repository.get_run("run-1")

    assert run is not None
    assert run.sources[0].evidence_ids == ["E1"]
    assert run.sources[0].citations[0].quote == "citation text"
