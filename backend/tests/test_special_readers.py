import base64

import fitz
import httpx
import pytest

from app.readers.github_reader import GithubReader
from app.readers.http_reader import ExtractionError, HttpReader
from app.readers.pdf_reader import PdfReader
from app.readers.router import ReaderRouter
from app.schemas import SearchHit


async def allow_url(url: str) -> None:
    return None


def hit(url: str) -> SearchHit:
    return SearchHit(source_id="source", title="Title", url=url, provider="mock")


@pytest.mark.asyncio
async def test_github_reader_uses_api_not_html() -> None:
    content = "GroundedSeek README content. " * 5
    reader = GithubReader(
        timeout=1,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                json={"encoding": "base64", "content": base64.b64encode(content.encode()).decode()},
            )
        ),
        validator=allow_url,
    )

    document = await reader.fetch(hit("https://github.com/example/project"))

    assert document.content == content.strip()


@pytest.mark.asyncio
async def test_router_routes_pdf_content_type_to_pdf_reader() -> None:
    pdf = fitz.open()
    page = pdf.new_page()
    page.insert_text((72, 72), "GroundedSeek PDF evidence. " * 10)
    data = pdf.tobytes()
    pdf.close()
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            headers={"content-type": "application/pdf"},
            content=data,
        )
    )
    router = ReaderRouter(
        HttpReader(transport=transport, validator=allow_url),
        PdfReader(
            timeout=1,
            max_response_bytes=1_000_000,
            max_page_chars=50_000,
            max_pdf_pages=2,
            transport=transport,
            validator=allow_url,
        ),
        GithubReader(timeout=1),
    )

    document = await router.fetch(hit("https://example.com/file.pdf"))

    assert "[Page 1]" in document.content


@pytest.mark.asyncio
async def test_pdf_reader_validates_redirect_target() -> None:
    checked: list[str] = []

    async def validator(url: str) -> None:
        checked.append(url)
        if "169.254.169.254" in url:
            raise ValueError("blocked")

    reader = PdfReader(
        timeout=1,
        max_response_bytes=1_000,
        max_page_chars=1_000,
        max_pdf_pages=1,
        validator=validator,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                302,
                headers={"location": "http://169.254.169.254/latest"},
            )
        ),
    )

    with pytest.raises(ValueError, match="blocked"):
        await reader.fetch(hit("https://example.com/file.pdf"))

    assert checked == ["https://example.com/file.pdf", "http://169.254.169.254/latest"]


@pytest.mark.asyncio
async def test_router_uses_playwright_only_after_static_extraction_failure() -> None:
    class FailingHttpReader:
        async def fetch(self, item: SearchHit):
            raise ExtractionError("static extraction failed")

    class BrowserReader:
        async def fetch(self, item: SearchHit):
            return "browser-document"

    router = ReaderRouter(
        FailingHttpReader(),  # type: ignore[arg-type]
        PdfReader(timeout=1, max_response_bytes=1, max_page_chars=1, max_pdf_pages=1),
        GithubReader(timeout=1),
        BrowserReader(),  # type: ignore[arg-type]
    )

    assert await router.fetch(hit("https://example.com/article")) == "browser-document"
