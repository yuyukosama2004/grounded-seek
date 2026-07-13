from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class SearchAnswerRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4_000)
    use_web: Literal[True] = Field(description="联网搜索必须由调用方显式启用。")
    allowed_domains: list[str] = Field(default_factory=list, max_length=10)


class RunRequest(SearchAnswerRequest):
    project_id: str | None = Field(default=None, min_length=1, max_length=128)


class SearchHit(BaseModel):
    source_id: str
    title: str
    url: str
    snippet: str = ""
    provider: str


class PageDocument(BaseModel):
    document_id: str
    source_id: str
    title: str
    url: str
    canonical_url: str
    content: str
    fetched_at: datetime
    content_hash: str


class Evidence(BaseModel):
    evidence_id: str
    document_id: str
    source_id: str
    title: str
    url: str
    quote: str
    chunk_index: int
    relevance_score: float


class SourceCard(BaseModel):
    source_id: str
    title: str
    url: str
    evidence_ids: list[str]
    citations: list["CitationPreview"] = Field(default_factory=list)


class CitationPreview(BaseModel):
    evidence_id: str
    quote: str


class SearchAnswerResponse(BaseModel):
    run_id: str
    status: Literal["completed"]
    answer: str
    sources: list[SourceCard]
    warnings: list[str]
    elapsed_ms: int


class RunStatusResponse(BaseModel):
    run_id: str
    status: Literal["queued", "running", "completed", "failed", "cancelling", "cancelled"]
    answer: str | None = None
    warnings: list[str] = Field(default_factory=list)
    sources: list[SourceCard] = Field(default_factory=list)
    current_step: str | None = None
    latest_event_sequence: int = 0


class RunCreatedResponse(BaseModel):
    run_id: str
    status: Literal["queued"]


class RunEvent(BaseModel):
    sequence: int
    event: str
    data: dict[str, object] = Field(default_factory=dict)
    created_at: datetime


class RuntimeSettingsResponse(BaseModel):
    search_provider: str
    ollama_chat_model: str
    ollama_embedding_model: str
    enable_embeddings: bool
    enable_playwright: bool


class ArtifactCitation(BaseModel):
    label: str
    source_id: str
    evidence_ids: list[str]
    verification_status: Literal["supported", "unknown", "conflicting"]
    claim_text: str | None = None


class ArtifactSource(BaseModel):
    source_id: str
    title: str
    url: str
    canonical_url: str
    provider: str
    document_ids: list[str]
    citation_label: str
    warnings: list[str] = Field(default_factory=list)


class ArtifactEvidence(BaseModel):
    evidence_id: str
    source_id: str
    document_id: str
    quote: str
    chunk_index: int
    relevance_score: float
    page_number: int | None = None
    content_hash: str | None = None


class ExecutionSummary(BaseModel):
    search_rounds: int
    query_count: int
    hit_count: int | None = None
    fetched_count: int | None = None
    failed_fetch_count: int | None = None
    evidence_count: int
    source_count: int
    elapsed_ms: int | None = None
    budget_limits_reached: list[str] = Field(default_factory=list)


class ResearchArtifact(BaseModel):
    schema_version: Literal[1] = 1
    run_id: str
    project_id: str | None = None
    question: str
    status: Literal["queued", "running", "completed", "failed", "cancelling", "cancelled"]
    answer: str | None = None
    citations: list[ArtifactCitation] = Field(default_factory=list)
    sources: list[ArtifactSource] = Field(default_factory=list)
    evidence: list[ArtifactEvidence] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    execution_summary: ExecutionSummary
    created_at: datetime
    completed_at: datetime | None = None
    truncated: bool = False
    total_evidence_count: int = 0


class CapabilityLimits(BaseModel):
    max_search_rounds: int
    max_total_queries: int
    max_search_results_per_query: int
    max_fetch_pages: int
    max_total_content_chars: int
    max_active_runs: int
    max_queued_runs: int


class CapabilitiesResponse(BaseModel):
    schema_version: Literal[1] = 1
    research_modes: list[Literal["standard"]]
    providers: list[str]
    readers: list[str]
    limits: CapabilityLimits
    enable_embeddings: bool
    enable_playwright: bool


class PublicError(BaseModel):
    code: str
    message: str
    retryable: bool


class ErrorResponse(BaseModel):
    error: PublicError


class ProjectCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=1_000)


class ProjectResponse(BaseModel):
    project_id: str
    title: str
    description: str | None = None
    created_at: datetime
    updated_at: datetime
    run_count: int = 0


class RunHistoryItem(BaseModel):
    run_id: str
    project_id: str | None = None
    question: str
    status: Literal["queued", "running", "completed", "failed", "cancelling", "cancelled"]
    created_at: datetime
    completed_at: datetime | None = None
