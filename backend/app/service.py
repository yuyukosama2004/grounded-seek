import asyncio
import hashlib
import re
import time
import uuid
from collections.abc import Iterable
from urllib.parse import urlsplit

from app.config import Settings
from app.ollama import OllamaClient, OllamaError
from app.providers.base import SearchProvider
from app.providers.searxng import SearchProviderError
from app.readers.http_reader import HttpReader, ReaderError
from app.readers.safe_url import URLBlockedError
from app.retrieval import rank_evidence, tokenize
from app.schemas import (
    CitationPreview,
    PageDocument,
    SearchAnswerRequest,
    SearchAnswerResponse,
    SearchHit,
    SourceCard,
)
from app.storage import SqliteRepository

INVALID_QUERY_WARNING = "The generated search query was invalid; the original question was used."


class ResearchError(RuntimeError):
    code = "RESEARCH_FAILED"


class SearchUnavailableError(ResearchError):
    code = "SEARCH_UNAVAILABLE"


class SearchEmptyError(ResearchError):
    code = "SEARCH_EMPTY"


class InsufficientEvidenceError(ResearchError):
    code = "INSUFFICIENT_EVIDENCE"


class ModelUnavailableError(ResearchError):
    code = "MODEL_UNAVAILABLE"


class ResearchService:
    def __init__(
        self,
        settings: Settings,
        provider: SearchProvider,
        reader: HttpReader,
        repository: SqliteRepository,
        ollama: OllamaClient,
    ) -> None:
        self.settings = settings
        self.provider = provider
        self.reader = reader
        self.repository = repository
        self.ollama = ollama
        self._llm_slots = asyncio.Semaphore(settings.max_concurrent_llm_calls)
        self._search_slots = asyncio.Semaphore(settings.max_concurrent_search_requests)
        self._fetch_slots = asyncio.Semaphore(settings.max_concurrent_fetches)

    async def answer(
        self,
        request: SearchAnswerRequest,
        *,
        run_id: str | None = None,
    ) -> SearchAnswerResponse:
        started = time.perf_counter()
        run_id = run_id or uuid.uuid4().hex
        warnings: list[str] = []
        await self.repository.initialize()
        if await self.repository.get_run(run_id) is None:
            await self.repository.create_run(run_id, request.question)
        else:
            await self.repository.set_run_status(run_id, "running")
        try:
            query, query_warnings = await self.prepare_query(request.question)
            warnings.extend(query_warnings)
            source_ids = await self.search_sources(query, request.allowed_domains)
            document_ids = await self.fetch_sources(run_id, source_ids, warnings)
            evidence_ids = await self.build_evidence(run_id, request.question, document_ids)
            return await self.synthesize_answer(
                run_id,
                request.question,
                evidence_ids,
                warnings,
                started,
            )
        except ResearchError as exc:
            await self.repository.fail_run(run_id, warnings or [str(exc)])
            raise

    async def generate_query(self, question: str) -> str:
        try:
            async with self._llm_slots:
                return await self.ollama.generate_query(question)
        except OllamaError as exc:
            raise ModelUnavailableError(
                "The local Ollama model is unavailable for query generation."
            ) from exc

    async def prepare_query(self, question: str) -> tuple[str, list[str]]:
        query = await self.generate_query(question)
        if _is_usable_query(query, question):
            return query, []
        return question, [INVALID_QUERY_WARNING]

    async def search_sources(self, query: str, allowed_domains: list[str]) -> list[str]:
        hits = await self.repository.get_search_cache(query, allowed_domains=allowed_domains)
        if hits is None:
            try:
                async with self._search_slots:
                    hits = await self.provider.search(
                        query,
                        max_results=self.settings.max_search_results_per_query,
                    )
            except SearchProviderError as exc:
                raise SearchUnavailableError("SearXNG is unavailable.") from exc
            hits = _prioritize_allowed_domains(hits, allowed_domains)
            await self.repository.put_search_cache(
                query,
                hits,
                ttl_seconds=self.settings.cache_search_ttl_seconds,
                allowed_domains=allowed_domains,
            )
        if not hits:
            raise SearchEmptyError("No search results were returned.")
        await self.repository.save_search_hits(hits)
        return [hit.source_id for hit in hits]

    async def fetch_sources(
        self,
        run_id: str,
        source_ids: list[str],
        warnings: list[str],
    ) -> list[str]:
        hits = await self.repository.get_search_hits(source_ids[: self.settings.max_fetch_pages])
        documents = await self._fetch_documents(hits, warnings)
        documents = _limit_total_content(documents, self.settings.max_total_content_chars)
        if not documents:
            message = _failure_message("No static webpage could be read.", warnings)
            raise InsufficientEvidenceError(message)
        for document in documents:
            await self.repository.save_document(document)
        return [document.document_id for document in documents]

    async def build_evidence(
        self,
        run_id: str,
        question: str,
        document_ids: list[str],
    ) -> list[str]:
        documents = await self.repository.get_documents(document_ids)
        evidence = rank_evidence(question, documents)
        if not evidence:
            raise InsufficientEvidenceError(
                "No relevant evidence could be extracted from webpages."
            )
        await self.repository.save_evidence(run_id, evidence)
        return [item.evidence_id for item in evidence]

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
        evidence = await self.repository.get_evidence(run_id, evidence_ids)
        warnings.extend(evidence_sufficiency_warnings(evidence))
        warnings.extend(conflict_warnings(evidence))
        answer = await self._generate_answer(question, evidence)
        warnings.extend(citation_warnings(answer, evidence))
        if complete_run:
            await self.repository.complete_run(run_id, answer, warnings)
        elapsed_ms = int((time.perf_counter() - (started or time.perf_counter())) * 1_000)
        return SearchAnswerResponse(
            run_id=run_id,
            status="completed",
            answer=answer,
            sources=_source_cards(evidence),
            warnings=warnings,
            elapsed_ms=elapsed_ms,
        )

    async def _fetch_documents(self, hits, warnings: list[str]) -> list[PageDocument]:
        documents: list[PageDocument] = []
        seen_hashes: set[str] = set()
        for hit in hits:
            try:
                document = await self.repository.get_cached_document(
                    hit.source_id,
                    ttl_seconds=self.settings.cache_page_ttl_seconds,
                )
                if document is None:
                    async with self._fetch_slots:
                        document = await self.reader.fetch(hit)
            except URLBlockedError:
                warnings.append(f"Blocked unsafe URL from {hit.title}.")
                continue
            except ReaderError as exc:
                warnings.append(f"Could not read {hit.title}: {exc}.")
                continue
            if document.content_hash not in seen_hashes:
                documents.append(document)
                seen_hashes.add(document.content_hash)
        return documents

    async def _generate_answer(self, question: str, evidence: Iterable) -> str:
        try:
            async with self._llm_slots:
                return await self.ollama.generate_answer(question, evidence)
        except OllamaError as exc:
            raise ModelUnavailableError(
                "The local Ollama model is unavailable for answer generation."
            ) from exc


def _source_cards(evidence) -> list[SourceCard]:
    sources: dict[str, SourceCard] = {}
    for item in evidence:
        source = sources.setdefault(
            item.source_id,
            SourceCard(source_id=item.source_id, title=item.title, url=item.url, evidence_ids=[]),
        )
        source.evidence_ids.append(item.evidence_id)
        source.citations.append(
            CitationPreview(evidence_id=item.evidence_id, quote=item.quote)
        )
    return list(sources.values())


def citation_warnings(answer: str, evidence: Iterable) -> list[str]:
    evidence = list(evidence)
    cited = set(re.findall(r"\[([A-Za-z0-9_-]+)\]", answer))
    source_ids = list(dict.fromkeys(item.source_id for item in evidence))
    available = set(source_ids).union(f"S{index}" for index, _ in enumerate(source_ids, start=1))
    unknown = sorted(cited.difference(available))
    if unknown:
        return [f"Answer cited unknown source IDs: {', '.join(unknown)}."]
    return []


def evidence_sufficiency_warnings(evidence: Iterable) -> list[str]:
    if len({item.source_id for item in evidence}) < 2:
        return ["Evidence comes from a single source; treat the conclusion as provisional."]
    return []


def conflict_warnings(evidence: Iterable) -> list[str]:
    quotes = [item.quote.lower() for item in evidence]
    if any(" not " in f" {quote} " or "不支持" in quote for quote in quotes) and any(
        " supported " in f" {quote} " or "支持" in quote for quote in quotes
    ):
        return [
            "Sources contain potentially conflicting statements; "
            "the answer should state uncertainty."
        ]
    return []


def _is_usable_query(query: str, question: str) -> bool:
    if not 3 <= len(query) <= 400 or "?" in query or "？" in query:
        return False
    question_tokens = set(tokenize(question))
    shared_tokens = question_tokens.intersection(tokenize(query))
    return len(shared_tokens) >= min(2, len(question_tokens))


def _failure_message(summary: str, warnings: list[str]) -> str:
    return f"{summary} {' '.join(warnings)}".strip()


def _limit_total_content(
    documents: list[PageDocument],
    max_total_content_chars: int,
) -> list[PageDocument]:
    remaining = max_total_content_chars
    limited: list[PageDocument] = []
    for document in documents:
        if remaining <= 0:
            break
        content = document.content[:remaining]
        if not content:
            continue
        if content != document.content:
            document = document.model_copy(
                update={
                    "content": content,
                    "content_hash": hashlib.sha256(content.encode()).hexdigest(),
                }
            )
        limited.append(document)
        remaining -= len(content)
    return limited


def _prioritize_allowed_domains(
    hits: list[SearchHit],
    allowed_domains: list[str],
) -> list[SearchHit]:
    normalized_domains = {domain.lower() for domain in allowed_domains}
    if not normalized_domains:
        return hits

    def is_allowed(hit: SearchHit) -> bool:
        hostname = (urlsplit(hit.url).hostname or "").lower()
        return any(
            hostname == domain or hostname.endswith(f".{domain}")
            for domain in normalized_domains
        )

    return sorted(hits, key=is_allowed, reverse=True)
