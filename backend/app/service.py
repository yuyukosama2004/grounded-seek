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

    async def answer(self, request: SearchAnswerRequest) -> SearchAnswerResponse:
        started = time.perf_counter()
        run_id = uuid.uuid4().hex
        warnings: list[str] = []
        await self.repository.initialize()
        await self.repository.create_run(run_id, request.question)
        try:
            query = await self._generate_query(request.question)
            if not _is_usable_query(query, request.question):
                query = request.question
                warnings.append(INVALID_QUERY_WARNING)
            hits = await self.repository.get_search_cache(
                query,
                allowed_domains=request.allowed_domains,
            )
            if hits is None:
                hits = await self._search(query)
                hits = _prioritize_allowed_domains(hits, request.allowed_domains)
                await self.repository.put_search_cache(
                    query,
                    hits,
                    ttl_seconds=self.settings.cache_search_ttl_seconds,
                    allowed_domains=request.allowed_domains,
                )
            if not hits:
                raise SearchEmptyError("No search results were returned.")

            documents = await self._fetch_documents(hits[: self.settings.max_fetch_pages], warnings)
            if not documents:
                message = _failure_message("No static webpage could be read.", warnings)
                raise InsufficientEvidenceError(message)
            for document in documents:
                await self.repository.save_document(document)

            evidence = rank_evidence(request.question, documents)
            if not evidence:
                raise InsufficientEvidenceError(
                    "No relevant evidence could be extracted from webpages."
                )
            await self.repository.save_evidence(run_id, evidence)

            answer = await self._generate_answer(request.question, evidence)
            await self.repository.complete_run(run_id, answer, warnings)
        except ResearchError as exc:
            await self.repository.fail_run(run_id, warnings or [str(exc)])
            raise

        elapsed_ms = int((time.perf_counter() - started) * 1_000)
        return SearchAnswerResponse(
            run_id=run_id,
            status="completed",
            answer=answer,
            sources=_source_cards(evidence),
            warnings=warnings,
            elapsed_ms=elapsed_ms,
        )

    async def _generate_query(self, question: str) -> str:
        try:
            return await self.ollama.generate_query(question)
        except OllamaError as exc:
            raise ModelUnavailableError(
                "The local Ollama model is unavailable for query generation."
            ) from exc

    async def _search(self, query: str):
        try:
            return await self.provider.search(
                query,
                max_results=self.settings.max_search_results_per_query,
            )
        except SearchProviderError as exc:
            raise SearchUnavailableError("SearXNG is unavailable.") from exc

    async def _fetch_documents(self, hits, warnings: list[str]) -> list[PageDocument]:
        documents: list[PageDocument] = []
        seen_hashes: set[str] = set()
        for hit in hits:
            try:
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
    return list(sources.values())


def _is_usable_query(query: str, question: str) -> bool:
    if not 3 <= len(query) <= 400 or "?" in query or "？" in query:
        return False
    question_tokens = set(tokenize(question))
    shared_tokens = question_tokens.intersection(tokenize(query))
    return len(shared_tokens) >= min(2, len(question_tokens))


def _failure_message(summary: str, warnings: list[str]) -> str:
    return f"{summary} {' '.join(warnings)}".strip()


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
