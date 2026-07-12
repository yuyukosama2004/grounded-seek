import hashlib
import ipaddress
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from urllib.parse import urljoin

import httpx
import trafilatura

from app.readers.safe_url import URLBlockedError, canonicalize_url, validate_public_url
from app.schemas import PageDocument, SearchHit


class ReaderError(RuntimeError):
    """Raised for safe HTTP fetch failures."""


class ExtractionError(ReaderError):
    """Raised when a page does not contain enough extractable text."""


class UnsupportedContentType(ReaderError):
    def __init__(self, content_type: str) -> None:
        super().__init__(f"unsupported response content type: {content_type or 'unknown'}")
        self.content_type = content_type


URLValidator = Callable[[str], Awaitable[None]]


class HttpReader:
    def __init__(
        self,
        *,
        timeout: float = 15.0,
        max_response_bytes: int = 3_000_000,
        max_page_chars: int = 50_000,
        transport: httpx.AsyncBaseTransport | None = None,
        validator: URLValidator | None = None,
        trusted_proxy_fake_ip_cidr: str | None = None,
    ) -> None:
        self.timeout = timeout
        self.max_response_bytes = max_response_bytes
        self.max_page_chars = max_page_chars
        self.transport = transport
        self.validator = validator
        self.trusted_proxy_network = (
            ipaddress.ip_network(trusted_proxy_fake_ip_cidr)
            if trusted_proxy_fake_ip_cidr is not None
            else None
        )

    async def fetch(self, hit: SearchHit) -> PageDocument:
        current_url = hit.url
        headers = {"User-Agent": "GroundedSeek/0.1 (+local research)"}

        async with httpx.AsyncClient(
            timeout=self.timeout,
            transport=self.transport,
            follow_redirects=False,
            headers=headers,
        ) as client:
            for _ in range(5):
                await self._validate(current_url)
                try:
                    async with client.stream("GET", current_url) as response:
                        if response.is_redirect:
                            location = response.headers.get("location")
                            if not location:
                                raise ReaderError("redirect response did not include a location")
                            current_url = urljoin(current_url, location)
                            continue
                        response.raise_for_status()
                        content_type = response.headers.get("content-type", "").lower()
                        if "html" not in content_type:
                            raise UnsupportedContentType(content_type)
                        html = await self._read_limited(response)
                except URLBlockedError:
                    raise
                except httpx.HTTPError as exc:
                    raise ReaderError("HTTP fetch failed") from exc
                return self._to_document(hit, current_url, html.decode("utf-8", errors="replace"))

        raise ReaderError("too many redirects")

    async def _read_limited(self, response: httpx.Response) -> bytes:
        chunks: list[bytes] = []
        total = 0
        async for chunk in response.aiter_bytes():
            total += len(chunk)
            if total > self.max_response_bytes:
                raise ReaderError("response exceeded the configured size limit")
            chunks.append(chunk)
        return b"".join(chunks)

    async def _validate(self, url: str) -> None:
        if self.validator is not None:
            await self.validator(url)
            return
        await validate_public_url(url, trusted_proxy_network=self.trusted_proxy_network)

    def _to_document(self, hit: SearchHit, url: str, html: str) -> PageDocument:
        content = trafilatura.extract(html, include_comments=False, include_tables=True)
        if not content or len(content.strip()) < 80:
            raise ExtractionError("page did not contain enough extractable text")
        content = content.strip()[: self.max_page_chars]
        content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
        return PageDocument(
            document_id=f"{hit.source_id}-{content_hash[:16]}",
            source_id=hit.source_id,
            title=hit.title,
            url=url,
            canonical_url=canonicalize_url(url),
            content=content,
            fetched_at=datetime.now(UTC),
            content_hash=content_hash,
        )
