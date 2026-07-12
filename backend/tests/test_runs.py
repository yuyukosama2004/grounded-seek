import asyncio
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.main import app, get_run_manager
from app.runs import RunManager, RunQueueFullError
from app.schemas import SearchAnswerRequest, SearchAnswerResponse
from app.storage import SqliteRepository


@pytest.mark.asyncio
async def test_queued_run_persists_status_and_ordered_events(tmp_path: Path) -> None:
    repository = SqliteRepository(tmp_path / "runs.db")
    await repository.initialize()
    await repository.create_queued_run("run-1", "question")
    await repository.set_run_status("run-1", "cancelling")
    await repository.append_event("run-1", "run.cancelling", {})

    run = await repository.get_run("run-1")
    events = await repository.list_events("run-1")

    assert run is not None and run.status == "cancelling"
    assert [event.event for event in events] == ["run.created", "run.cancelling"]


class ImmediateService:
    def __init__(self, repository: SqliteRepository, settings: Settings) -> None:
        self.repository = repository
        self.settings = settings

    async def prepare_query(self, question: str) -> tuple[str, list[str]]:
        return question, []

    async def search_sources(self, query: str, allowed_domains: list[str]) -> list[str]:
        return ["source-1"]

    async def fetch_sources(
        self,
        run_id: str,
        source_ids: list[str],
        warnings: list[str],
    ) -> list[str]:
        return ["document-1"]

    async def build_evidence(
        self,
        run_id: str,
        question: str,
        document_ids: list[str],
    ) -> list[str]:
        return ["E1", "E2"]

    async def synthesize_answer(
        self,
        run_id: str,
        question: str,
        evidence_ids: list[str],
        warnings: list[str],
        started: float | None = None,
        *,
        complete_run: bool = True,
    ) -> SearchAnswerResponse:
        if complete_run:
            await self.repository.complete_run(run_id, "Answer [S1]", [])
        return SearchAnswerResponse(
            run_id=run_id,
            status="completed",
            answer="Answer [S1]",
            sources=[],
            warnings=[],
            elapsed_ms=1,
        )


class BlockingService(ImmediateService):
    def __init__(self, repository: SqliteRepository, settings: Settings) -> None:
        super().__init__(repository, settings)
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def synthesize_answer(
        self,
        run_id: str,
        question: str,
        evidence_ids: list[str],
        warnings: list[str],
        started: float | None = None,
        *,
        complete_run: bool = True,
    ) -> SearchAnswerResponse:
        self.started.set()
        await self.release.wait()
        return await super().synthesize_answer(
            run_id,
            question,
            evidence_ids,
            warnings,
            started,
            complete_run=complete_run,
        )


def make_manager(
    tmp_path: Path,
    service_type: type[ImmediateService | BlockingService] = ImmediateService,
    **settings_values: int,
) -> RunManager:
    settings = Settings(database_path=tmp_path / "runs.db", **settings_values)
    repository = SqliteRepository(settings.database_path)
    return RunManager(service_type(repository, settings), repository, settings)


async def wait_for_terminal(manager: RunManager, run_id: str) -> None:
    for _ in range(100):
        run = await manager.repository.get_run(run_id)
        if run is not None and run.status in {"completed", "failed", "cancelled"}:
            return
        await asyncio.sleep(0.01)
    raise AssertionError("run did not complete")


async def wait_for_event(manager: RunManager, run_id: str, name: str) -> None:
    for _ in range(100):
        events = await manager.repository.list_events(run_id)
        if any(event.event == name for event in events):
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"{name} was not persisted")


@pytest.mark.asyncio
async def test_run_manager_runs_workflow_and_persists_lifecycle_events(tmp_path: Path) -> None:
    manager = make_manager(tmp_path)
    run_id = await manager.create(SearchAnswerRequest(question="Question", use_web=True))

    await wait_for_terminal(manager, run_id)
    await wait_for_event(manager, run_id, "run.completed")
    run = await manager.repository.get_run(run_id)
    events = await manager.repository.list_events(run_id)

    assert run is not None and run.status == "completed"
    assert [event.event for event in events] == [
        "run.created",
        "run.started",
        *("run.step" for _ in range(8)),
        "run.completed",
    ]
    assert [event.data["node"] for event in events if event.event == "run.step"] == [
        "normalize_input",
        "route_question",
        "build_plan",
        "generate_queries",
        "search_sources",
        "fetch_documents",
        "build_evidence",
        "answer",
    ]


@pytest.mark.asyncio
async def test_run_manager_cancels_running_run(tmp_path: Path) -> None:
    manager = make_manager(tmp_path, BlockingService)
    service = manager.service
    assert isinstance(service, BlockingService)
    run_id = await manager.create(SearchAnswerRequest(question="Question", use_web=True))
    await service.started.wait()

    assert await manager.cancel(run_id)
    await wait_for_terminal(manager, run_id)
    await wait_for_event(manager, run_id, "run.cancelled")
    events = await manager.repository.list_events(run_id)

    assert events[0].event == "run.created"
    assert events[1].event == "run.started"
    assert events[-2].event == "run.cancelling"
    assert events[-1].event == "run.cancelled"


@pytest.mark.asyncio
async def test_run_manager_enforces_queued_run_limit(tmp_path: Path) -> None:
    manager = make_manager(tmp_path, BlockingService, max_active_runs=1, max_queued_runs=1)
    service = manager.service
    assert isinstance(service, BlockingService)
    first_run = await manager.create(SearchAnswerRequest(question="First", use_web=True))
    await service.started.wait()
    second_run = await manager.create(SearchAnswerRequest(question="Second", use_web=True))

    with pytest.raises(RunQueueFullError):
        await manager.create(SearchAnswerRequest(question="Third", use_web=True))

    second_status = await manager.repository.get_run(second_run)
    assert second_status is not None and second_status.status == "queued"
    assert await manager.cancel(first_run)
    assert await manager.cancel(second_run)


@pytest.mark.asyncio
async def test_manager_marks_interrupted_runs_failed_on_startup(tmp_path: Path) -> None:
    manager = make_manager(tmp_path)
    await manager.repository.initialize()
    await manager.repository.create_queued_run("interrupted", "Question")

    await manager.startup()
    run = await manager.repository.get_run("interrupted")
    events = await manager.repository.list_events("interrupted")

    assert run is not None and run.status == "failed"
    assert run.warnings == ["Run interrupted by process restart."]
    assert [event.event for event in events] == ["run.created", "run.failed"]
    assert events[-1].data == {"code": "RUN_INTERRUPTED"}


@pytest.mark.asyncio
async def test_run_api_replays_persisted_events_from_last_event_id(tmp_path: Path) -> None:
    manager = make_manager(tmp_path)
    app.dependency_overrides[get_run_manager] = lambda: manager
    try:
        run_id = await manager.create(SearchAnswerRequest(question="Question", use_web=True))
        await wait_for_terminal(manager, run_id)
        await wait_for_event(manager, run_id, "run.completed")
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                f"/api/v1/runs/{run_id}/events",
                headers={"Last-Event-ID": "1"},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert "id: 1\nevent:" not in response.text
    assert "id: 2\nevent: run.started" in response.text
    assert "event: run.completed" in response.text


@pytest.mark.asyncio
async def test_run_api_creates_reads_and_cancels_a_run(tmp_path: Path) -> None:
    manager = make_manager(tmp_path, BlockingService)
    service = manager.service
    assert isinstance(service, BlockingService)
    app.dependency_overrides[get_run_manager] = lambda: manager
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            created = await client.post(
                "/api/v1/runs",
                json={"question": "Question", "use_web": True},
            )
            run_id = created.json()["run_id"]
            await service.started.wait()
            current = await client.get(f"/api/v1/runs/{run_id}")
            cancelled = await client.post(f"/api/v1/runs/{run_id}/cancel")
            await wait_for_terminal(manager, run_id)
    finally:
        app.dependency_overrides.clear()

    assert created.status_code == 202
    assert current.json()["status"] == "running"
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelling"
