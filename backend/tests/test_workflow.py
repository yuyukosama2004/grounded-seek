import pytest

from app.schemas import SearchAnswerRequest, SearchAnswerResponse
from app.workflow import build_research_workflow


@pytest.mark.asyncio
async def test_workflow_normalizes_input_and_executes_once() -> None:
    calls: list[str] = []

    class Operations:
        async def prepare_query(self, question: str) -> tuple[str, list[str]]:
            calls.append("query")
            return question, []

        async def search_sources(self, query: str, allowed_domains: list[str]) -> list[str]:
            calls.append("search")
            return ["source-1"]

        async def fetch_sources(
            self,
            run_id: str,
            source_ids: list[str],
            warnings: list[str],
        ) -> list[str]:
            calls.append("fetch")
            return ["document-1"]

        async def build_evidence(
            self,
            run_id: str,
            question: str,
            document_ids: list[str],
        ) -> list[str]:
            calls.append("evidence")
            return ["E1"]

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
            calls.append("answer")
            calls.append(question)
            return SearchAnswerResponse(
                run_id="run-1",
                status="completed",
                answer="Answer [S1]",
                sources=[],
                warnings=[],
                elapsed_ms=1,
            )

    workflow = build_research_workflow(
        Operations(),
        SearchAnswerRequest(question="  GroundedSeek  ", use_web=True),
        max_search_rounds=1,
        max_total_queries=1,
    )
    result = await workflow.ainvoke({"run_id": "run-1", "question": "  GroundedSeek  "})

    assert calls == ["query", "search", "fetch", "evidence", "answer", "GroundedSeek"]
    assert result["search_round"] == 1
    assert result["answer"].answer == "Answer [S1]"
    diagram = workflow.get_graph().draw_mermaid()
    assert "normalize_input" in diagram and "build_evidence" in diagram


@pytest.mark.asyncio
async def test_workflow_rejects_a_search_round_above_the_hard_limit() -> None:
    class Operations:
        async def prepare_query(self, question: str) -> tuple[str, list[str]]:
            return question, []

        async def search_sources(self, query: str, allowed_domains: list[str]) -> list[str]:
            return []

        async def fetch_sources(
            self,
            run_id: str,
            source_ids: list[str],
            warnings: list[str],
        ) -> list[str]:
            return []

        async def build_evidence(
            self,
            run_id: str,
            question: str,
            document_ids: list[str],
        ) -> list[str]:
            return []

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
            raise AssertionError("answer node must not run")

    workflow = build_research_workflow(
        Operations(),
        SearchAnswerRequest(question="Question", use_web=True),
        max_search_rounds=0,
        max_total_queries=1,
    )

    with pytest.raises(RuntimeError, match="SEARCH_ROUND_LIMIT_REACHED"):
        await workflow.ainvoke({"run_id": "run-1", "question": "Question"})
