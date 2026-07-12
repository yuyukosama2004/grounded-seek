import base64
import hashlib
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from urllib.parse import urlsplit

import httpx

from app.readers.http_reader import ReaderError
from app.readers.safe_url import canonicalize_url, validate_public_url
from app.schemas import PageDocument, SearchHit


class GithubReader:
    def __init__(
        self,
        *,
        timeout: float,
        transport: httpx.AsyncBaseTransport | None = None,
        validator: Callable[[str], Awaitable[None]] | None = None,
    ) -> None:
        self.timeout = timeout
        self.transport = transport
        self.validator = validator

    async def fetch(self, hit: SearchHit) -> PageDocument:
        parts = [part for part in urlsplit(hit.url).path.split("/") if part]
        if urlsplit(hit.url).hostname not in {"github.com", "www.github.com"} or len(parts) < 2:
            raise ReaderError("GitHub reader requires a repository URL")
        api_url = f"https://api.github.com/repos/{parts[0]}/{parts[1]}/readme"
        await self._validate(hit.url)
        await self._validate(api_url)
        try:
            async with httpx.AsyncClient(timeout=self.timeout, transport=self.transport) as client:
                response = await client.get(
                    api_url,
                    headers={"Accept": "application/vnd.github+json"},
                )
                response.raise_for_status()
        except httpx.HTTPError as exc:
            raise ReaderError("GitHub API fetch failed") from exc
        payload = response.json()
        if payload.get("encoding") != "base64" or not isinstance(payload.get("content"), str):
            raise ReaderError("GitHub API did not return README content")
        content = base64.b64decode(payload["content"]).decode("utf-8", errors="replace").strip()
        if len(content) < 80:
            raise ReaderError("GitHub README did not contain enough text")
        content_hash = hashlib.sha256(content.encode()).hexdigest()
        return PageDocument(
            document_id=f"{hit.source_id}-{content_hash[:16]}",
            source_id=hit.source_id,
            title=hit.title,
            url=hit.url,
            canonical_url=canonicalize_url(hit.url),
            content=content,
            fetched_at=datetime.now(UTC),
            content_hash=content_hash,
        )

    async def _validate(self, url: str) -> None:
        if self.validator is not None:
            await self.validator(url)
            return
        await validate_public_url(url)
