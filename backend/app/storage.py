import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import aiosqlite

from app.schemas import Evidence, PageDocument, SearchHit


class SqliteRepository:
    """Small SQLite persistence layer for phase-1 runs and cached search results."""

    def __init__(self, database_path: Path) -> None:
        self.database_path = database_path

    async def initialize(self) -> None:
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self.database_path) as database:
            await database.execute("PRAGMA foreign_keys = ON")
            await database.execute("PRAGMA journal_mode = WAL")
            await database.executescript(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY,
                    question TEXT NOT NULL,
                    status TEXT NOT NULL,
                    answer TEXT,
                    warnings_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL,
                    completed_at TEXT
                );
                CREATE TABLE IF NOT EXISTS search_cache (
                    cache_key TEXT PRIMARY KEY,
                    hits_json TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sources (
                    id TEXT PRIMARY KEY,
                    canonical_url TEXT UNIQUE NOT NULL,
                    title TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS document_versions (
                    id TEXT PRIMARY KEY,
                    source_id TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    content TEXT NOT NULL,
                    fetched_at TEXT NOT NULL,
                    UNIQUE(source_id, content_hash),
                    FOREIGN KEY(source_id) REFERENCES sources(id)
                );
                CREATE TABLE IF NOT EXISTS evidence (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    document_id TEXT NOT NULL,
                    source_id TEXT NOT NULL,
                    chunk_index INTEGER NOT NULL,
                    quote TEXT NOT NULL,
                    relevance_score REAL NOT NULL,
                    FOREIGN KEY(run_id) REFERENCES runs(id),
                    FOREIGN KEY(document_id) REFERENCES document_versions(id),
                    FOREIGN KEY(source_id) REFERENCES sources(id)
                );
                """
            )
            await database.commit()

    async def create_run(self, run_id: str, question: str) -> None:
        await self._execute(
            "INSERT INTO runs (id, question, status, created_at) VALUES (?, ?, ?, ?)",
            (run_id, question, "running", _utc_now()),
        )

    async def complete_run(self, run_id: str, answer: str, warnings: list[str]) -> None:
        await self._execute(
            """
            UPDATE runs
            SET status = ?, answer = ?, warnings_json = ?, completed_at = ?
            WHERE id = ?
            """,
            ("completed", answer, json.dumps(warnings, ensure_ascii=False), _utc_now(), run_id),
        )

    async def fail_run(self, run_id: str, warnings: list[str]) -> None:
        await self._execute(
            """
            UPDATE runs
            SET status = ?, warnings_json = ?, completed_at = ?
            WHERE id = ?
            """,
            ("failed", json.dumps(warnings, ensure_ascii=False), _utc_now(), run_id),
        )

    async def get_search_cache(
        self,
        query: str,
        *,
        allowed_domains: list[str] | None = None,
    ) -> list[SearchHit] | None:
        cache_key = _cache_key(query, allowed_domains)
        async with aiosqlite.connect(self.database_path) as database:
            cursor = await database.execute(
                "SELECT hits_json, expires_at FROM search_cache WHERE cache_key = ?", (cache_key,)
            )
            row = await cursor.fetchone()
        if row is None:
            return None
        if datetime.fromisoformat(row[1]) <= datetime.now(UTC):
            await self._execute("DELETE FROM search_cache WHERE cache_key = ?", (cache_key,))
            return None
        return [SearchHit.model_validate(hit) for hit in json.loads(row[0])]

    async def put_search_cache(
        self,
        query: str,
        hits: list[SearchHit],
        *,
        ttl_seconds: int,
        allowed_domains: list[str] | None = None,
    ) -> None:
        expires_at = datetime.now(UTC) + timedelta(seconds=ttl_seconds)
        await self._execute(
            """
            INSERT INTO search_cache (cache_key, hits_json, expires_at)
            VALUES (?, ?, ?)
            ON CONFLICT(cache_key) DO UPDATE SET
                hits_json = excluded.hits_json,
                expires_at = excluded.expires_at
            """,
            (
                _cache_key(query, allowed_domains),
                json.dumps([hit.model_dump() for hit in hits], ensure_ascii=False),
                expires_at.isoformat(),
            ),
        )

    async def save_document(self, document: PageDocument) -> None:
        async with aiosqlite.connect(self.database_path) as database:
            await database.execute("PRAGMA foreign_keys = ON")
            await database.execute(
                """
                INSERT INTO sources (id, canonical_url, title)
                VALUES (?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET title = excluded.title
                """,
                (document.source_id, document.canonical_url, document.title),
            )
            await database.execute(
                """
                INSERT OR IGNORE INTO document_versions
                    (id, source_id, content_hash, content, fetched_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    document.document_id,
                    document.source_id,
                    document.content_hash,
                    document.content,
                    document.fetched_at.isoformat(),
                ),
            )
            await database.commit()

    async def save_evidence(self, run_id: str, evidence: list[Evidence]) -> None:
        async with aiosqlite.connect(self.database_path) as database:
            await database.execute("PRAGMA foreign_keys = ON")
            await database.executemany(
                """
                INSERT INTO evidence
                    (id, run_id, document_id, source_id, chunk_index, quote, relevance_score)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        f"{run_id}-{item.evidence_id}",
                        run_id,
                        item.document_id,
                        item.source_id,
                        item.chunk_index,
                        item.quote,
                        item.relevance_score,
                    )
                    for item in evidence
                ],
            )
            await database.commit()

    async def _execute(self, query: str, values: tuple[object, ...]) -> None:
        async with aiosqlite.connect(self.database_path) as database:
            await database.execute("PRAGMA foreign_keys = ON")
            await database.execute(query, values)
            await database.commit()


def _cache_key(query: str, allowed_domains: list[str] | None = None) -> str:
    domains = ",".join(sorted(allowed_domains or []))
    return hashlib.sha256(f"{query}\n{domains}".encode()).hexdigest()


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()
