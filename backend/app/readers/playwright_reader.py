import hashlib
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

import trafilatura

from app.readers.http_reader import ExtractionError, ReaderError
from app.readers.safe_url import canonicalize_url, validate_public_url
from app.schemas import PageDocument, SearchHit


class PlaywrightReader:
    def __init__(
        self,
        *,
        timeout: float,
        max_page_chars: int,
        validator: Callable[[str], Awaitable[None]] | None = None,
    ) -> None:
        self.timeout = timeout
        self.max_page_chars = max_page_chars
        self.validator = validator

    async def fetch(self, hit: SearchHit) -> PageDocument:
        await self._validate(hit.url)
        try:
            from playwright.async_api import async_playwright

            async with async_playwright() as playwright:
                browser = await playwright.chromium.launch(headless=True)
                page = await browser.new_page()
                try:
                    await page.goto(
                        hit.url,
                        wait_until="domcontentloaded",
                        timeout=int(self.timeout * 1_000),
                    )
                    url, html = page.url, await page.content()
                finally:
                    await browser.close()
        except Exception as exc:
            raise ReaderError("Playwright page fetch failed") from exc
        await self._validate(url)
        content = trafilatura.extract(html, include_comments=False, include_tables=True)
        if not content or len(content.strip()) < 80:
            raise ExtractionError("browser page did not contain enough extractable text")
        content = content.strip()[: self.max_page_chars]
        content_hash = hashlib.sha256(content.encode()).hexdigest()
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

    async def _validate(self, url: str) -> None:
        if self.validator is not None:
            await self.validator(url)
            return
        await validate_public_url(url)
