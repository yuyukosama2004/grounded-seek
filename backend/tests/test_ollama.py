import json

import httpx
import pytest

from app.ollama import OllamaClient


@pytest.mark.asyncio
async def test_ollama_client_disables_thinking_for_bounded_query_generation() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        assert payload["think"] is False
        assert payload["stream"] is False
        return httpx.Response(200, json={"response": "GroundedSeek 搜索"})

    client = OllamaClient(
        "http://ollama.test",
        "qwen3.5:4b",
        transport=httpx.MockTransport(handler),
    )

    assert await client.generate_query("GroundedSeek 如何搜索？") == "GroundedSeek 搜索"
