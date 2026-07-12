from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.schemas import PageDocument, SearchHit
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
