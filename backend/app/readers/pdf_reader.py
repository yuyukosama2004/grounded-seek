import asyncio
import hashlib
import ipaddress
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from urllib.parse import urljoin

import fitz
import httpx

from app.readers.http_reader import ReaderError
from app.readers.safe_url import canonicalize_url, validate_public_url
from app.schemas import PageDocument, SearchHit


class PdfReader:
    def __init__(
        self,
        *,
        timeout: float,
        max_response_bytes: int,
        max_page_chars: int,
        max_pdf_pages: int,
        transport: httpx.AsyncBaseTransport | None = None,
        validator: Callable[[str], Awaitable[None]] | None = None,
        trusted_proxy_fake_ip_cidr: str | None = None,
    ) -> None:
        self.timeout = timeout
        self.max_response_bytes = max_response_bytes
        self.max_page_chars = max_page_chars
        self.max_pdf_pages = max_pdf_pages
        self.transport = transport
        self.validator = validator
        self.trusted_proxy_network = (
            ipaddress.ip_network(trusted_proxy_fake_ip_cidr)
            if trusted_proxy_fake_ip_cidr is not None
            else None
        )

    async def fetch(self, hit: SearchHit) -> PageDocument:
        current_url = hit.url
        async with httpx.AsyncClient(
            timeout=self.timeout, transport=self.transport, follow_redirects=False
        ) as client:
            for _ in range(5):
                await self._validate(current_url)
                try:
                    response = await client.get(current_url)
                except httpx.HTTPError as exc:
                    raise ReaderError("PDF fetch failed") from exc
                if response.is_redirect:
                    location = response.headers.get("location")
                    if not location:
                        raise ReaderError("redirect response did not include a location")
                    current_url = urljoin(current_url, location)
                    continue
                try:
                    response.raise_for_status()
                except httpx.HTTPError as exc:
                    raise ReaderError("PDF fetch failed") from exc
                break
            else:
                raise ReaderError("too many redirects")
        if "pdf" not in response.headers.get("content-type", "").lower():
            raise ReaderError("response is not a PDF document")
        if len(response.content) > self.max_response_bytes:
            raise ReaderError("response exceeded the configured size limit")
        content = await asyncio.to_thread(_extract, response.content, self.max_pdf_pages)
        if len(content.strip()) < 80:
            raise ReaderError("PDF did not contain enough extractable text")
        content = content.strip()[: self.max_page_chars]
        content_hash = hashlib.sha256(content.encode()).hexdigest()
        return PageDocument(
            document_id=f"{hit.source_id}-{content_hash[:16]}",
            source_id=hit.source_id,
            title=hit.title,
            url=str(response.url),
            canonical_url=canonicalize_url(str(response.url)),
            content=content,
            fetched_at=datetime.now(UTC),
            content_hash=content_hash,
        )

    async def _validate(self, url: str) -> None:
        if self.validator is not None:
            await self.validator(url)
            return
        await validate_public_url(url, trusted_proxy_network=self.trusted_proxy_network)


def _extract(data: bytes, max_pages: int) -> str:
    try:
        document = fitz.open(stream=data, filetype="pdf")
    except fitz.FileDataError as exc:
        raise ReaderError("PDF could not be parsed") from exc
    try:
        return "\n\n".join(
            f"[Page {index + 1}]\n{page.get_text()}"
            for index, page in enumerate(document[:max_pages])
        )
    finally:
        document.close()
