import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import aiosqlite

from app.artifacts import build_citations
from app.migrations import apply_migrations
from app.readers.safe_url import canonicalize_url
from app.schemas import (
    ArtifactEvidence,
    ArtifactSource,
    CitationPreview,
    Evidence,
    ExecutionSummary,
    PageDocument,
    ProjectCreateRequest,
    ProjectResponse,
    ResearchArtifact,
    RunEvent,
    RunHistoryItem,
    RunStatusResponse,
    SearchHit,
    SourceCard,
)


class SqliteRepository:
    """Small SQLite persistence layer for phase-1 runs and cached search results."""

    def __init__(self, database_path: Path) -> None:
        self.database_path = database_path

    async def initialize(self) -> None:
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self.database_path) as database:
            await database.execute("PRAGMA foreign_keys = ON")
            await database.execute("PRAGMA journal_mode = WAL")
            await apply_migrations(database)

    async def create_run(self, run_id: str, question: str, project_id: str | None = None) -> None:
        await self._ensure_project_exists(project_id)
        await self._execute(
            """
            INSERT INTO runs (id, question, status, created_at, project_id)
            VALUES (?, ?, ?, ?, ?)
            """,
            (run_id, question, "running", _utc_now(), project_id),
        )

    async def create_queued_run(
        self, run_id: str, question: str, project_id: str | None = None
    ) -> None:
        await self._ensure_project_exists(project_id)
        await self._execute(
            """
            INSERT INTO runs (id, question, status, created_at, project_id)
            VALUES (?, ?, ?, ?, ?)
            """,
            (run_id, question, "queued", _utc_now(), project_id),
        )
        await self.append_event(run_id, "run.created", {"status": "queued"})

    async def get_run(self, run_id: str) -> RunStatusResponse | None:
        async with aiosqlite.connect(self.database_path) as database:
            cursor = await database.execute(
                "SELECT id, status, answer, warnings_json FROM runs WHERE id = ?", (run_id,)
            )
            row = await cursor.fetchone()
        if row is None:
            return None
        return RunStatusResponse(
            run_id=row[0],
            status=row[1],
            answer=row[2],
            warnings=json.loads(row[3]),
            sources=await self.get_run_sources(run_id),
        )

    async def get_run_sources(self, run_id: str) -> list[SourceCard]:
        async with aiosqlite.connect(self.database_path) as database:
            cursor = await database.execute(
                """
                SELECT evidence.id, evidence.source_id, sources.title, sources.canonical_url,
                       evidence.quote
                FROM evidence
                JOIN sources ON sources.id = evidence.source_id
                WHERE evidence.run_id = ?
                ORDER BY evidence.rowid
                """,
                (run_id,),
            )
            rows = await cursor.fetchall()

        sources: dict[str, SourceCard] = {}
        for evidence_id, source_id, title, url, quote in rows:
            source = sources.setdefault(
                source_id,
                SourceCard(source_id=source_id, title=title, url=url, evidence_ids=[]),
            )
            short_id = evidence_id.removeprefix(f"{run_id}-")
            source.evidence_ids.append(short_id)
            source.citations.append(CitationPreview(evidence_id=short_id, quote=quote))
        return list(sources.values())

    async def get_research_artifact(self, run_id: str) -> ResearchArtifact | None:
        async with aiosqlite.connect(self.database_path) as database:
            cursor = await database.execute(
                """
                SELECT id, project_id, question, status, answer, warnings_json,
                       created_at, completed_at
                FROM runs WHERE id = ?
                """,
                (run_id,),
            )
            run = await cursor.fetchone()
            if run is None:
                return None
            cursor = await database.execute(
                """
                SELECT evidence.id, evidence.source_id, sources.title, sources.canonical_url,
                       evidence.document_id, evidence.quote, evidence.chunk_index,
                       evidence.relevance_score, document_versions.content_hash
                FROM evidence
                JOIN sources ON sources.id = evidence.source_id
                JOIN document_versions ON document_versions.id = evidence.document_id
                WHERE evidence.run_id = ?
                ORDER BY evidence.rowid
                """,
                (run_id,),
            )
            evidence_rows = await cursor.fetchall()
            cursor = await database.execute(
                """
                SELECT event, data_json FROM run_events
                WHERE run_id = ? ORDER BY sequence
                """,
                (run_id,),
            )
            events = await cursor.fetchall()

        warnings = json.loads(run[5])
        sources: dict[str, ArtifactSource] = {}
        source_evidence: dict[str, list[str]] = {}
        evidence: list[ArtifactEvidence] = []
        for row in evidence_rows:
            evidence_id = row[0].removeprefix(f"{run_id}-")
            source = sources.setdefault(
                row[1],
                ArtifactSource(
                    source_id=row[1],
                    title=row[2],
                    url=row[3],
                    canonical_url=row[3],
                    provider="persisted-search",
                    document_ids=[],
                    citation_label="",
                ),
            )
            if row[4] not in source.document_ids:
                source.document_ids.append(row[4])
            source_evidence.setdefault(row[1], []).append(evidence_id)
            evidence.append(
                ArtifactEvidence(
                    evidence_id=evidence_id,
                    source_id=row[1],
                    document_id=row[4],
                    quote=row[5],
                    chunk_index=row[6],
                    relevance_score=row[7],
                    content_hash=row[8],
                )
            )

        source_list = list(sources.values())
        for index, source in enumerate(source_list, start=1):
            source.citation_label = f"S{index}"
        event_nodes = [
            json.loads(event[1]).get("node")
            for event in events
            if event[0] == "run.step"
        ]
        search_rounds = sum(node == "search_sources" for node in event_nodes)
        created_at = datetime.fromisoformat(run[6])
        completed_at = datetime.fromisoformat(run[7]) if run[7] else None
        elapsed_ms = (
            max(0, int((completed_at - created_at).total_seconds() * 1_000))
            if completed_at is not None
            else None
        )

        return ResearchArtifact(
            run_id=run[0],
            project_id=run[1],
            question=run[2],
            status=run[3],
            answer=run[4],
            citations=build_citations(run[4], list(source_evidence.items()), warnings),
            sources=source_list,
            evidence=evidence,
            warnings=warnings,
            errors=warnings if run[3] == "failed" else [],
            execution_summary=ExecutionSummary(
                search_rounds=search_rounds,
                query_count=search_rounds,
                evidence_count=len(evidence),
                source_count=len(source_list),
                elapsed_ms=elapsed_ms,
            ),
            created_at=created_at,
            completed_at=completed_at,
            total_evidence_count=len(evidence),
        )

    async def create_project(self, request: ProjectCreateRequest) -> ProjectResponse:
        project_id = uuid.uuid4().hex
        now = _utc_now()
        await self._execute(
            """
            INSERT INTO projects (id, title, description, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (project_id, request.title.strip(), request.description, now, now),
        )
        return ProjectResponse(
            project_id=project_id,
            title=request.title.strip(),
            description=request.description,
            created_at=now,
            updated_at=now,
        )

    async def get_project(self, project_id: str) -> ProjectResponse | None:
        async with aiosqlite.connect(self.database_path) as database:
            cursor = await database.execute(
                """
                SELECT projects.id, projects.title, projects.description, projects.created_at,
                       projects.updated_at, COUNT(runs.id)
                FROM projects LEFT JOIN runs ON runs.project_id = projects.id
                WHERE projects.id = ? GROUP BY projects.id
                """,
                (project_id,),
            )
            row = await cursor.fetchone()
        return _project_from_row(row) if row else None

    async def list_projects(self) -> list[ProjectResponse]:
        async with aiosqlite.connect(self.database_path) as database:
            cursor = await database.execute(
                """
                SELECT projects.id, projects.title, projects.description, projects.created_at,
                       projects.updated_at, COUNT(runs.id)
                FROM projects LEFT JOIN runs ON runs.project_id = projects.id
                GROUP BY projects.id ORDER BY projects.updated_at DESC, projects.id
                """
            )
            rows = await cursor.fetchall()
        return [_project_from_row(row) for row in rows]

    async def list_runs(self, project_id: str | None = None) -> list[RunHistoryItem]:
        query = """
            SELECT id, project_id, question, status, created_at, completed_at FROM runs
        """
        values: tuple[object, ...] = ()
        if project_id is not None:
            query += " WHERE project_id = ?"
            values = (project_id,)
        query += " ORDER BY created_at DESC, id"
        async with aiosqlite.connect(self.database_path) as database:
            cursor = await database.execute(query, values)
            rows = await cursor.fetchall()
        return [
            RunHistoryItem(
                run_id=row[0],
                project_id=row[1],
                question=row[2],
                status=row[3],
                created_at=row[4],
                completed_at=row[5],
            )
            for row in rows
        ]

    async def set_run_status(self, run_id: str, status: str) -> None:
        await self._execute("UPDATE runs SET status = ? WHERE id = ?", (status, run_id))

    async def count_runs(self, status: str) -> int:
        async with aiosqlite.connect(self.database_path) as database:
            cursor = await database.execute("SELECT COUNT(*) FROM runs WHERE status = ?", (status,))
            return (await cursor.fetchone())[0]

    async def fail_interrupted_runs(self) -> list[str]:
        async with aiosqlite.connect(self.database_path) as database:
            cursor = await database.execute(
                "SELECT id FROM runs WHERE status IN ('queued', 'running', 'cancelling')"
            )
            run_ids = [row[0] for row in await cursor.fetchall()]
            if run_ids:
                await database.execute(
                    """
                    UPDATE runs
                    SET status = ?, warnings_json = ?, completed_at = ?
                    WHERE status IN ('queued', 'running', 'cancelling')
                    """,
                    (
                        "failed",
                        json.dumps(["Run interrupted by process restart."]),
                        _utc_now(),
                    ),
                )
                await database.commit()
        for run_id in run_ids:
            await self.append_event(run_id, "run.failed", {"code": "RUN_INTERRUPTED"})
        return run_ids

    async def append_event(self, run_id: str, event: str, data: dict[str, object]) -> RunEvent:
        async with aiosqlite.connect(self.database_path) as database:
            await database.execute("PRAGMA foreign_keys = ON")
            await database.execute("BEGIN IMMEDIATE")
            cursor = await database.execute(
                "SELECT COALESCE(MAX(sequence), 0) + 1 FROM run_events WHERE run_id = ?", (run_id,)
            )
            sequence = (await cursor.fetchone())[0]
            created_at = _utc_now()
            await database.execute(
                "INSERT INTO run_events VALUES (?, ?, ?, ?, ?)",
                (run_id, sequence, event, json.dumps(data, ensure_ascii=False), created_at),
            )
            await database.commit()
        return RunEvent(
            sequence=sequence,
            event=event,
            data=data,
            created_at=datetime.fromisoformat(created_at),
        )

    async def list_events(self, run_id: str, after_sequence: int = 0) -> list[RunEvent]:
        async with aiosqlite.connect(self.database_path) as database:
            cursor = await database.execute(
                """SELECT sequence, event, data_json, created_at FROM run_events
                WHERE run_id = ? AND sequence > ? ORDER BY sequence""",
                (run_id, after_sequence),
            )
            rows = await cursor.fetchall()
        return [
            RunEvent(sequence=row[0], event=row[1], data=json.loads(row[2]), created_at=row[3])
            for row in rows
        ]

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

    async def save_search_hits(self, hits: list[SearchHit]) -> None:
        async with aiosqlite.connect(self.database_path) as database:
            await database.execute("PRAGMA foreign_keys = ON")
            await database.executemany(
                """
                INSERT INTO sources (id, canonical_url, title)
                VALUES (?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    canonical_url = excluded.canonical_url,
                    title = excluded.title
                """,
                [(hit.source_id, canonicalize_url(hit.url), hit.title) for hit in hits],
            )
            await database.commit()

    async def get_search_hits(self, source_ids: list[str]) -> list[SearchHit]:
        if not source_ids:
            return []
        placeholders = ", ".join("?" for _ in source_ids)
        async with aiosqlite.connect(self.database_path) as database:
            cursor = await database.execute(
                f"SELECT id, title, canonical_url FROM sources WHERE id IN ({placeholders})",
                source_ids,
            )
            rows = await cursor.fetchall()
        hits = {
            row[0]: SearchHit(
                source_id=row[0], title=row[1], url=row[2], provider="persisted-search"
            )
            for row in rows
        }
        return [hits[source_id] for source_id in source_ids if source_id in hits]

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

    async def get_cached_document(self, source_id: str, *, ttl_seconds: int) -> PageDocument | None:
        async with aiosqlite.connect(self.database_path) as database:
            cursor = await database.execute(
                """
                SELECT document_versions.id, sources.title, sources.canonical_url,
                       document_versions.content, document_versions.fetched_at,
                       document_versions.content_hash
                FROM document_versions
                JOIN sources ON sources.id = document_versions.source_id
                WHERE document_versions.source_id = ?
                ORDER BY document_versions.fetched_at DESC LIMIT 1
                """,
                (source_id,),
            )
            row = await cursor.fetchone()
        expires_at = datetime.now(UTC) - timedelta(seconds=ttl_seconds)
        if row is None or datetime.fromisoformat(row[4]) <= expires_at:
            return None
        return PageDocument(
            document_id=row[0],
            source_id=source_id,
            title=row[1],
            url=row[2],
            canonical_url=row[2],
            content=row[3],
            fetched_at=row[4],
            content_hash=row[5],
        )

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

    async def get_documents(self, document_ids: list[str]) -> list[PageDocument]:
        if not document_ids:
            return []
        placeholders = ", ".join("?" for _ in document_ids)
        async with aiosqlite.connect(self.database_path) as database:
            cursor = await database.execute(
                f"""
                SELECT document_versions.id, document_versions.source_id, sources.title,
                       sources.canonical_url, document_versions.content,
                       document_versions.fetched_at, document_versions.content_hash
                FROM document_versions
                JOIN sources ON sources.id = document_versions.source_id
                WHERE document_versions.id IN ({placeholders})
                """,
                document_ids,
            )
            rows = await cursor.fetchall()
        documents = {
            row[0]: PageDocument(
                document_id=row[0],
                source_id=row[1],
                title=row[2],
                url=row[3],
                canonical_url=row[3],
                content=row[4],
                fetched_at=row[5],
                content_hash=row[6],
            )
            for row in rows
        }
        return [documents[document_id] for document_id in document_ids if document_id in documents]

    async def get_evidence(self, run_id: str, evidence_ids: list[str]) -> list[Evidence]:
        if not evidence_ids:
            return []
        async with aiosqlite.connect(self.database_path) as database:
            cursor = await database.execute(
                """
                SELECT evidence.id, evidence.document_id, evidence.source_id, sources.title,
                       sources.canonical_url, evidence.quote, evidence.chunk_index,
                       evidence.relevance_score
                FROM evidence
                JOIN sources ON sources.id = evidence.source_id
                WHERE evidence.run_id = ?
                """,
                (run_id,),
            )
            rows = await cursor.fetchall()
        evidence = {
            row[0].removeprefix(f"{run_id}-"): Evidence(
                evidence_id=row[0].removeprefix(f"{run_id}-"),
                document_id=row[1],
                source_id=row[2],
                title=row[3],
                url=row[4],
                quote=row[5],
                chunk_index=row[6],
                relevance_score=row[7],
            )
            for row in rows
        }
        return [evidence[evidence_id] for evidence_id in evidence_ids if evidence_id in evidence]

    async def _execute(self, query: str, values: tuple[object, ...]) -> None:
        async with aiosqlite.connect(self.database_path) as database:
            await database.execute("PRAGMA foreign_keys = ON")
            await database.execute(query, values)
            await database.commit()

    async def _ensure_project_exists(self, project_id: str | None) -> None:
        if project_id is None:
            return
        if await self.get_project(project_id) is None:
            raise ProjectNotFoundError(project_id)


class ProjectNotFoundError(LookupError):
    pass


def _project_from_row(row: tuple[object, ...]) -> ProjectResponse:
    return ProjectResponse(
        project_id=str(row[0]),
        title=str(row[1]),
        description=row[2] if isinstance(row[2], str) else None,
        created_at=str(row[3]),
        updated_at=str(row[4]),
        run_count=int(row[5]),
    )


def _cache_key(query: str, allowed_domains: list[str] | None = None) -> str:
    domains = ",".join(sorted(allowed_domains or []))
    return hashlib.sha256(f"{query}\n{domains}".encode()).hexdigest()


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()
