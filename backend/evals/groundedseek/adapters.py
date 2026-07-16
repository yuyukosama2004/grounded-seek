from __future__ import annotations

import asyncio
import json
import tempfile
import time
from pathlib import Path
from typing import Any

import httpx
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.main import app, get_run_manager
from app.providers.base import SearchProvider
from app.readers.http_reader import HttpReader
from app.readers.safe_url import validate_public_url
from app.runs import RunManager
from app.schemas import Evidence, SearchHit
from app.service import ResearchService
from app.storage import SqliteRepository

from .models import CaseResult, DatasetCase


class AdapterError(RuntimeError):
    pass


class GroundedSeekHttpAdapter:
    def __init__(self, config: dict[str, Any]) -> None:
        self.base_url = str(config["base_url"]).rstrip("/")
        self.timeout = float(config.get("timeout_seconds", 120))
        self.poll_interval = float(config.get("poll_interval_seconds", 0.25))
        self.headers = dict(config.get("headers", {}))

    async def execute(self, case: DatasetCase) -> CaseResult:
        started = time.perf_counter()
        try:
            async with AsyncClient(
                base_url=self.base_url,
                headers=self.headers,
                timeout=self.timeout,
            ) as client:
                artifact = await _run_through_http(
                    client,
                    case.input,
                    self.poll_interval,
                    self.timeout,
                )
        except (
            httpx.HTTPError,
            AdapterError,
            KeyError,
            TypeError,
            ValueError,
        ) as exception:
            return _error_result(case.case_id, exception, started)
        return CaseResult(
            case_id=case.case_id,
            status="completed",
            artifact=artifact,
            usage={"total_latency_ms": _elapsed_ms(started)},
        )


class FixtureRunAdapter:
    def __init__(self, fixture_path: Path) -> None:
        self.fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
        if self.fixture.get("schema_version") != "1":
            raise AdapterError("only fixture schema_version 1 is supported")
        self._temporary_directory = tempfile.TemporaryDirectory(
            ignore_cleanup_errors=True
        )
        settings = Settings(
            database_path=Path(self._temporary_directory.name) / "grounded-seek-eval.db",
            max_search_rounds=1,
            max_total_queries=1,
        )
        repository = SqliteRepository(settings.database_path)
        provider = FixtureSearchProvider(self.fixture)
        reader = FixtureHttpReader(self.fixture)
        ollama = FixtureOllama(self.fixture)
        service = ResearchService(
            settings=settings,
            provider=provider,
            reader=reader,
            repository=repository,
            ollama=ollama,
        )
        self.manager = RunManager(service, repository, settings)
        self.provider = provider

    async def execute(self, case: DatasetCase) -> CaseResult:
        started = time.perf_counter()
        app.dependency_overrides[get_run_manager] = lambda: self.manager
        try:
            transport = ASGITransport(app=app)
            async with AsyncClient(
                transport=transport,
                base_url="http://fixture",
            ) as client:
                artifact = await _run_through_http(client, case.input, 0.01, 10)
        except (
            httpx.HTTPError,
            AdapterError,
            KeyError,
            TypeError,
            ValueError,
        ) as exception:
            return _error_result(case.case_id, exception, started)
        finally:
            app.dependency_overrides.pop(get_run_manager, None)
        return CaseResult(
            case_id=case.case_id,
            status="completed",
            artifact=artifact,
            usage={"total_latency_ms": _elapsed_ms(started)},
        )

    def close(self) -> None:
        self._temporary_directory.cleanup()


class FixtureSearchProvider(SearchProvider):
    name = "eval42-fixture"

    def __init__(self, fixture: dict[str, Any]) -> None:
        self.by_query = {
            case["query"]: case
            for case in fixture["cases"].values()
        }
        self.calls: list[dict[str, Any]] = []

    async def search(self, query: str, *, max_results: int) -> list[SearchHit]:
        case = self.by_query.get(query)
        if case is None:
            raise AdapterError(f"fixture has no search result for query: {query}")
        self.calls.append({"query": query})
        return [
            SearchHit.model_validate(hit)
            for hit in case.get("search_hits", [])[:max_results]
        ]


class FixtureOllama:
    def __init__(self, fixture: dict[str, Any]) -> None:
        self.by_question = {
            case["question"]: case
            for case in fixture["cases"].values()
        }

    async def generate_query(self, question: str) -> str:
        case = self._case(question)
        return str(case["query"])

    async def generate_answer(self, question: str, evidence: list[Evidence]) -> str:
        if not evidence:
            raise AdapterError("fixture answer generation requires evidence")
        answer = self._case(question).get("answer")
        if not isinstance(answer, str) or not answer:
            raise AdapterError("fixture case has no answer")
        return answer

    def _case(self, question: str) -> dict[str, Any]:
        case = self.by_question.get(question)
        if case is None:
            raise AdapterError(f"fixture has no Ollama output for question: {question}")
        return case


class FixtureHttpReader(HttpReader):
    def __init__(self, fixture: dict[str, Any]) -> None:
        pages = {
            url: html
            for case in fixture["cases"].values()
            for url, html in case.get("pages", {}).items()
        }

        def handler(request: httpx.Request) -> httpx.Response:
            html = pages.get(str(request.url))
            if html is None:
                return httpx.Response(404, headers={"content-type": "text/html"})
            return httpx.Response(
                200,
                headers={"content-type": "text/html"},
                text=html,
            )

        async def validator(url: str) -> None:
            if url in pages:
                return
            await validate_public_url(url)

        super().__init__(
            transport=httpx.MockTransport(handler),
            validator=validator,
        )


async def _run_through_http(
    client: AsyncClient,
    case_input: dict[str, Any],
    poll_interval: float,
    timeout: float,
) -> dict[str, Any]:
    payload = {
        "question": case_input["question"],
        "use_web": True,
        "allowed_domains": list(case_input.get("allowed_domains", [])),
    }
    created = await client.post("/api/v1/runs", json=payload)
    if created.status_code != 202:
        raise AdapterError(f"run creation returned HTTP {created.status_code}")
    run_id = str(created.json()["run_id"])
    deadline = time.monotonic() + timeout
    while True:
        current = await client.get(f"/api/v1/runs/{run_id}")
        if current.status_code != 200:
            raise AdapterError(f"run status returned HTTP {current.status_code}")
        status = current.json()["status"]
        if status in {"completed", "failed", "cancelled"}:
            break
        if time.monotonic() >= deadline:
            raise AdapterError("run polling timed out")
        await asyncio.sleep(poll_interval)
    response = await client.get(
        f"/api/v1/runs/{run_id}/result",
        params={
            "include_evidence": "true",
            "max_evidence_items": 50,
            "max_quote_chars": 4000,
        },
    )
    if response.status_code != 200:
        raise AdapterError(f"run result returned HTTP {response.status_code}")
    return response.json()


def _error_result(case_id: str, exception: Exception, started: float) -> CaseResult:
    return CaseResult(
        case_id=case_id,
        status="error",
        usage={"total_latency_ms": _elapsed_ms(started)},
        error={
            "type": "adapter_error",
            "message": str(exception)[:500],
            "retryable": isinstance(exception, httpx.TransportError),
        },
    )


def _elapsed_ms(started: float) -> int:
    return max(0, int((time.perf_counter() - started) * 1000))
