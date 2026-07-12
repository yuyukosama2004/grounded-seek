from pathlib import Path

import pytest

from app.schemas import SearchHit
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
