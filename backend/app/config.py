from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


class Settings(BaseSettings):
    """Runtime configuration for the stage-1 single-process service."""

    model_config = SettingsConfigDict(env_file=BACKEND_ENV_FILE, extra="ignore")

    database_path: Path = Path("data/grounded_seek.db")
    searxng_base_url: str = "http://localhost:8080"
    ollama_base_url: str = "http://localhost:11434"
    ollama_chat_model: str = "qwen3.5:4b"
    ollama_embedding_model: str = "nomic-embed-text"
    max_active_runs: int = Field(default=2, ge=1)
    max_queued_runs: int = Field(default=8, ge=0)
    max_concurrent_llm_calls: int = Field(default=1, ge=1)
    max_concurrent_search_requests: int = Field(default=2, ge=1)
    max_concurrent_fetches: int = Field(default=4, ge=1)
    max_search_rounds: int = Field(default=2, ge=1, le=2)
    max_total_queries: int = Field(default=2, ge=1, le=2)
    max_search_results_per_query: int = Field(default=5, ge=1)
    max_fetch_pages: int = Field(default=3, ge=1)
    max_total_content_chars: int = Field(default=80_000, ge=1)
    max_response_bytes: int = Field(default=3_000_000, ge=1)
    max_page_chars: int = Field(default=50_000, ge=1)
    max_pdf_pages: int = Field(default=20, ge=1)
    fetch_timeout_seconds: float = 15.0
    cache_search_ttl_seconds: int = 1_800
    cache_page_ttl_seconds: int = 86_400
    trusted_proxy_fake_ip_cidr: str | None = None
    enable_playwright: bool = False
    enable_embeddings: bool = False


@lru_cache
def get_settings() -> Settings:
    return Settings()
