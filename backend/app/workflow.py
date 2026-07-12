import time
from collections.abc import Awaitable, Callable
from typing import Protocol, TypedDict

from langgraph.graph import END, START, StateGraph

from app.schemas import SearchAnswerRequest, SearchAnswerResponse


class ResearchState(TypedDict, total=False):
    run_id: str
    question: str
    normalized_question: str
    allowed_domains: list[str]
    need_search: bool
    route: str
    plan: list[str]
    queries: list[str]
    search_hit_ids: list[str]
    document_ids: list[str]
    evidence_ids: list[str]
    enough_evidence: bool
    warnings: list[str]
    search_round: int
    max_search_rounds: int
    answer: SearchAnswerResponse
    error: str


class ResearchWorkflowOperations(Protocol):
    async def prepare_query(self, question: str) -> tuple[str, list[str]]: ...

    async def search_sources(self, query: str, allowed_domains: list[str]) -> list[str]: ...

    async def fetch_sources(
        self,
        run_id: str,
        source_ids: list[str],
        warnings: list[str],
    ) -> list[str]: ...

    async def build_evidence(
        self,
        run_id: str,
        question: str,
        document_ids: list[str],
    ) -> list[str]: ...

    async def synthesize_answer(
        self,
        run_id: str,
        question: str,
        evidence_ids: list[str],
        warnings: list[str],
        started: float | None = None,
        *,
        complete_run: bool = True,
    ) -> SearchAnswerResponse: ...


def build_research_workflow(
    operations: ResearchWorkflowOperations,
    request: SearchAnswerRequest,
    *,
    max_search_rounds: int,
    max_total_queries: int,
    on_node: Callable[[str], Awaitable[None]] | None = None,
    complete_run: bool = True,
):
    started = time.perf_counter()

    async def emit_node(name: str) -> None:
        if on_node is not None:
            await on_node(name)

    async def normalize_input(state: ResearchState) -> ResearchState:
        await emit_node("normalize_input")
        return {
            "normalized_question": state["question"].strip(),
            "allowed_domains": request.allowed_domains,
            "warnings": [],
            "search_round": 1,
            "max_search_rounds": max_search_rounds,
        }

    async def route_question(state: ResearchState) -> ResearchState:
        await emit_node("route_question")
        return {"need_search": True, "route": "web"}

    async def build_plan(state: ResearchState) -> ResearchState:
        await emit_node("build_plan")
        return {"plan": [state["normalized_question"]]}

    async def generate_queries(state: ResearchState) -> ResearchState:
        await emit_node("generate_queries")
        if state["search_round"] > state["max_search_rounds"]:
            raise RuntimeError("SEARCH_ROUND_LIMIT_REACHED")
        if max_total_queries < 1:
            raise RuntimeError("QUERY_LIMIT_REACHED")
        query, warnings = await operations.prepare_query(state["normalized_question"])
        queries = [*state.get("queries", []), query]
        return {
            "queries": queries,
            "search_round": len(queries),
            "warnings": [*state["warnings"], *warnings],
        }

    async def search_sources(state: ResearchState) -> ResearchState:
        await emit_node("search_sources")
        source_ids = await operations.search_sources(state["queries"][-1], state["allowed_domains"])
        return {"search_hit_ids": source_ids}

    async def fetch_documents(state: ResearchState) -> ResearchState:
        await emit_node("fetch_documents")
        document_ids = await operations.fetch_sources(
            state["run_id"], state["search_hit_ids"], state["warnings"]
        )
        return {"document_ids": document_ids}

    async def build_evidence(state: ResearchState) -> ResearchState:
        await emit_node("build_evidence")
        evidence_ids = await operations.build_evidence(
            state["run_id"], state["normalized_question"], state["document_ids"]
        )
        return {"evidence_ids": evidence_ids, "enough_evidence": len(evidence_ids) >= 2}

    def after_evidence(state: ResearchState) -> str:
        if (
            not state["enough_evidence"]
            and state["search_round"] < state["max_search_rounds"]
            and len(state["queries"]) < max_total_queries
        ):
            return "generate_queries"
        return "answer"

    async def answer(state: ResearchState) -> ResearchState:
        await emit_node("answer")
        response = await operations.synthesize_answer(
            state["run_id"],
            state["normalized_question"],
            state["evidence_ids"],
            state["warnings"],
            started,
            complete_run=complete_run,
        )
        return {"answer": response}

    graph = StateGraph(ResearchState)
    graph.add_node("normalize_input", normalize_input)
    graph.add_node("route_question", route_question)
    graph.add_node("build_plan", build_plan)
    graph.add_node("generate_queries", generate_queries)
    graph.add_node("search_sources", search_sources)
    graph.add_node("fetch_documents", fetch_documents)
    graph.add_node("build_evidence", build_evidence)
    graph.add_node("answer", answer)
    graph.add_edge(START, "normalize_input")
    graph.add_edge("normalize_input", "route_question")
    graph.add_edge("route_question", "build_plan")
    graph.add_edge("build_plan", "generate_queries")
    graph.add_edge("generate_queries", "search_sources")
    graph.add_edge("search_sources", "fetch_documents")
    graph.add_edge("fetch_documents", "build_evidence")
    graph.add_conditional_edges("build_evidence", after_evidence)
    graph.add_edge("answer", END)
    return graph.compile()
