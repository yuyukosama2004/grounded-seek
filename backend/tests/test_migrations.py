import json
from pathlib import Path

import aiosqlite
import pytest

from app.storage import SqliteRepository


@pytest.mark.asyncio
async def test_initialize_records_the_base_schema_migration(tmp_path: Path) -> None:
    database_path = tmp_path / "runs.db"

    await SqliteRepository(database_path).initialize()

    async with aiosqlite.connect(database_path) as database:
        cursor = await database.execute("SELECT version FROM schema_migrations")
        assert [row[0] for row in await cursor.fetchall()] == [1, 2]


@pytest.mark.asyncio
async def test_initialize_upgrades_a_legacy_database_without_losing_runs(tmp_path: Path) -> None:
    database_path = tmp_path / "legacy.db"
    async with aiosqlite.connect(database_path) as database:
        await database.execute(
            """
            CREATE TABLE runs (
                id TEXT PRIMARY KEY,
                question TEXT NOT NULL,
                status TEXT NOT NULL,
                answer TEXT,
                warnings_json TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL,
                completed_at TEXT
            )
            """
        )
        await database.execute(
            """
            INSERT INTO runs (id, question, status, created_at)
            VALUES ('legacy-run', 'legacy question', 'completed', '2026-07-13T00:00:00+00:00')
            """
        )
        await database.commit()

    repository = SqliteRepository(database_path)
    await repository.initialize()

    async with aiosqlite.connect(database_path) as database:
        cursor = await database.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'run_events'"
        )
        assert await cursor.fetchone() is not None
        cursor = await database.execute("SELECT question FROM runs WHERE id = 'legacy-run'")
        assert (await cursor.fetchone())[0] == "legacy question"
        cursor = await database.execute("SELECT project_id FROM runs WHERE id = 'legacy-run'")
        assert (await cursor.fetchone())[0] is None


@pytest.mark.asyncio
async def test_initialize_is_idempotent(tmp_path: Path) -> None:
    database_path = tmp_path / "runs.db"
    repository = SqliteRepository(database_path)

    await repository.initialize()
    await repository.initialize()

    async with aiosqlite.connect(database_path) as database:
        cursor = await database.execute("SELECT COUNT(*) FROM schema_migrations")
        assert (await cursor.fetchone())[0] == 2


def test_research_artifact_draft_covers_the_current_user_visible_result() -> None:
    fixture_path = Path(__file__).parent / "fixtures" / "research_artifact_v1_draft.json"
    artifact = json.loads(fixture_path.read_text(encoding="utf-8"))

    assert artifact["schema_version"] == 1
    assert artifact["answer"].endswith("[S1]")
    assert artifact["citations"][0]["evidence_ids"] == ["E1"]
    assert artifact["sources"][0]["citation_label"] == "S1"
    assert artifact["evidence"][0]["document_id"] == "document-1"
    assert artifact["warnings"] == []
