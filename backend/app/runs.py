import asyncio
import uuid

from app.config import Settings
from app.schemas import RunRequest, SearchAnswerRequest
from app.service import ResearchError, ResearchService
from app.storage import SqliteRepository
from app.workflow import build_research_workflow


class RunQueueFullError(RuntimeError):
    pass


class RunManager:
    def __init__(
        self,
        service: ResearchService,
        repository: SqliteRepository,
        settings: Settings,
    ) -> None:
        self.service = service
        self.repository = repository
        self.settings = settings
        self.tasks: dict[str, asyncio.Task[None]] = {}
        self._active_slots = asyncio.Semaphore(settings.max_active_runs)
        self._create_lock = asyncio.Lock()
        self._startup_lock = asyncio.Lock()
        self._started = False

    async def startup(self) -> None:
        if self._started:
            return
        async with self._startup_lock:
            if self._started:
                return
            await self.repository.initialize()
            await self.repository.fail_interrupted_runs()
            self._started = True

    async def create(self, request: RunRequest | SearchAnswerRequest) -> str:
        await self.startup()
        async with self._create_lock:
            if await self.repository.count_runs("queued") >= self.settings.max_queued_runs:
                raise RunQueueFullError("The run queue is full.")
            run_id = uuid.uuid4().hex
            project_id = request.project_id if isinstance(request, RunRequest) else None
            await self.repository.create_queued_run(run_id, request.question, project_id)
            task = asyncio.create_task(self._execute(run_id, request))
            self.tasks[run_id] = task
            task.add_done_callback(lambda _: self.tasks.pop(run_id, None))
            return run_id

    async def cancel(self, run_id: str) -> bool:
        task = self.tasks.get(run_id)
        if task is None or task.done():
            return False
        await self.repository.set_run_status(run_id, "cancelling")
        await self.repository.append_event(run_id, "run.cancelling", {})
        task.cancel()
        return True

    async def _execute(self, run_id: str, request: SearchAnswerRequest) -> None:
        try:
            async with self._active_slots:
                await self.repository.set_run_status(run_id, "running")
                await self.repository.append_event(run_id, "run.started", {})

                async def publish_step(node: str) -> None:
                    await self.repository.append_event(run_id, "run.step", {"node": node})

                workflow = build_research_workflow(
                    self.service,
                    request,
                    max_search_rounds=self.settings.max_search_rounds,
                    max_total_queries=self.settings.max_total_queries,
                    on_node=publish_step,
                    complete_run=False,
                )
                result = await workflow.ainvoke({"run_id": run_id, "question": request.question})
        except asyncio.CancelledError:
            await self.repository.append_event(run_id, "run.cancelled", {})
            await self.repository.set_run_status(run_id, "cancelled")
            raise
        except ResearchError as exc:
            await self.repository.append_event(run_id, "run.failed", {"code": exc.code})
            await self.repository.fail_run(run_id, [str(exc)])
        except Exception:
            await self.repository.append_event(run_id, "run.failed", {"code": "RESEARCH_FAILED"})
            await self.repository.fail_run(run_id, ["Run failed unexpectedly."])
        else:
            await self.repository.append_event(run_id, "run.completed", {})
            response = result["answer"]
            await self.repository.complete_run(run_id, response.answer, response.warnings)
