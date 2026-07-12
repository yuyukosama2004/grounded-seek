from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration for the stage-1 single-process service."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_path: Path = Path("data/grounded_seek.db")
    searxng_base_url: str = "http://localhost:8080"
    ollama_base_url: str = "http://localhost:11434"
    ollama_chat_model: str = "qwen3.5:4b"
    max_search_results_per_query: int = 5
    max_fetch_pages: int = 3
    max_response_bytes: int = 3_000_000
    max_page_chars: int = 50_000
    fetch_timeout_seconds: float = 15.0
    cache_search_ttl_seconds: int = 1_800
    trusted_proxy_fake_ip_cidr: str | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
