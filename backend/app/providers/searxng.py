import hashlib
from typing import Any

import httpx

from app.providers.base import SearchProvider
from app.schemas import SearchHit


class SearchProviderError(RuntimeError):
    """Raised when a search provider cannot produce a valid response."""


class SearXNGProvider(SearchProvider):
    name = "searxng"

    def __init__(
        self,
        base_url: str,
        *,
        timeout: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.transport = transport

    async def search(self, query: str, *, max_results: int) -> list[SearchHit]:
        params = {
            "q": query,
            "format": "json",
            "language": "zh-CN",
            "safesearch": 1,
        }
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout,
                transport=self.transport,
            ) as client:
                response = await client.get(f"{self.base_url}/search", params=params)
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise SearchProviderError("SearXNG search request failed") from exc

        if not isinstance(payload, dict):
            raise SearchProviderError("SearXNG returned an unexpected response")

        hits: list[SearchHit] = []
        for item in payload.get("results", []):
            hit = self._parse_hit(item)
            if hit is not None:
                hits.append(hit)
            if len(hits) >= max_results:
                break
        return hits

    def _parse_hit(self, item: Any) -> SearchHit | None:
        if not isinstance(item, dict):
            return None
        url = item.get("url")
        title = item.get("title")
        if not isinstance(url, str) or not isinstance(title, str) or not url or not title:
            return None
        source_id = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
        snippet = item.get("content")
        return SearchHit(
            source_id=source_id,
            title=title,
            url=url,
            snippet=snippet if isinstance(snippet, str) else "",
            provider=self.name,
        )
