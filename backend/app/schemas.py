from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class SearchAnswerRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4_000)
    use_web: Literal[True] = Field(description="联网搜索必须由调用方显式启用。")
    allowed_domains: list[str] = Field(default_factory=list, max_length=10)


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


class SearchAnswerResponse(BaseModel):
    run_id: str
    status: Literal["completed"]
    answer: str
    sources: list[SourceCard]
    warnings: list[str]
    elapsed_ms: int
