import httpx
import pytest

from app.providers.searxng import SearXNGProvider


@pytest.mark.asyncio
async def test_searxng_provider_parses_valid_hits() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/search"
        assert request.url.params["q"] == "GroundedSeek"
        assert request.url.params["format"] == "json"
        return httpx.Response(
            200,
            json={
                "results": [
                    {"title": "Valid", "url": "https://example.com/article", "content": "text"},
                    {"title": "Missing URL"},
                ]
            },
        )

    provider = SearXNGProvider(
        "http://searxng.test",
        transport=httpx.MockTransport(handler),
    )

    hits = await provider.search("GroundedSeek", max_results=5)

    assert len(hits) == 1
    assert hits[0].title == "Valid"
    assert hits[0].provider == "searxng"
