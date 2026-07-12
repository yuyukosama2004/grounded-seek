import httpx
import pytest

from app.readers.http_reader import HttpReader, ReaderError
from app.readers.safe_url import URLBlockedError
from app.schemas import SearchHit


async def allow_url(url: str) -> None:
    return None


@pytest.mark.asyncio
async def test_http_reader_extracts_static_page_content() -> None:
    html = """
    <html><head><title>Ignored page title</title></head><body>
    <article><h1>GroundedSeek</h1><p>Static page text that is long enough to pass extraction.</p>
    <p>It contains evidence for a test question and excludes navigation content.</p></article>
    </body></html>
    """

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/html"}, text=html)

    reader = HttpReader(transport=httpx.MockTransport(handler), validator=allow_url)
    hit = SearchHit(
        source_id="source-1",
        title="Search title",
        url="https://example.com/article",
        provider="mock",
    )

    document = await reader.fetch(hit)

    assert document.title == "Search title"
    assert "Static page text" in document.content
    assert document.canonical_url == "https://example.com/article"


@pytest.mark.asyncio
async def test_http_reader_enforces_response_size_limit() -> None:
    reader = HttpReader(
        max_response_bytes=10,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                headers={"content-type": "text/html"},
                text="<html><body>more than ten bytes</body></html>",
            )
        ),
        validator=allow_url,
    )
    hit = SearchHit(
        source_id="source-1",
        title="Search title",
        url="https://example.com/article",
        provider="mock",
    )

    with pytest.raises(ReaderError, match="size limit"):
        await reader.fetch(hit)


@pytest.mark.asyncio
async def test_http_reader_validates_redirect_targets() -> None:
    checked_urls: list[str] = []

    async def validator(url: str) -> None:
        checked_urls.append(url)
        if "169.254.169.254" in url:
            raise URLBlockedError("non-public IP addresses are not allowed")

    reader = HttpReader(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                302,
                headers={"location": "http://169.254.169.254/latest/meta-data/"},
            )
        ),
        validator=validator,
    )
    hit = SearchHit(
        source_id="source-1",
        title="Search title",
        url="https://example.com/article",
        provider="mock",
    )

    with pytest.raises(URLBlockedError):
        await reader.fetch(hit)

    assert checked_urls == [
        "https://example.com/article",
        "http://169.254.169.254/latest/meta-data/",
    ]
