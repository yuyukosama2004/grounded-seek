from typing import Any

import pytest

from app.mcp import MAX_EVIDENCE_ITEMS, McpProtocol, validate_local_api_base_url


class FakeApi:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, object] | None]] = []
        self.result_status = "completed"

    async def get(self, path: str, *, params: dict[str, object] | None = None) -> dict[str, Any]:
        self.calls.append(("GET", path, params))
        if path == "/api/v1/capabilities":
            return {"schema_version": 1, "providers": ["searxng"]}
        if path.endswith("/result"):
            return {
                "run_id": "run-1",
                "status": self.result_status,
                "evidence": [{"quote": "evidence"}],
                "truncated": False,
            }
        return {
            "run_id": "run-1",
            "status": "running",
            "current_step": "search_sources",
            "latest_event_sequence": 4,
            "warnings": [],
        }

    async def post(self, path: str, *, payload: dict[str, object] | None = None) -> dict[str, Any]:
        self.calls.append(("POST", path, payload))
        if path == "/api/v1/runs":
            return {"run_id": "run-1", "status": "queued"}
        return {"run_id": "run-1", "status": "cancelling"}


@pytest.mark.asyncio
async def test_mcp_initialize_lists_tools_and_uses_api_for_research() -> None:
    api = FakeApi()
    protocol = McpProtocol(api)  # type: ignore[arg-type]

    initialized = await protocol.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    tools = await protocol.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    started = await protocol.handle(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "research_start",
                "arguments": {"question": "What changed?", "use_web": True},
            },
        }
    )
    status = await protocol.handle(
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "research_status", "arguments": {"run_id": "run-1"}},
        }
    )

    assert initialized is not None
    assert initialized["result"]["capabilities"] == {"tools": {"listChanged": False}}  # type: ignore[index]
    assert tools is not None
    assert [tool["name"] for tool in tools["result"]["tools"]] == [  # type: ignore[index]
        "research_capabilities",
        "research_start",
        "research_status",
        "research_result",
        "research_cancel",
    ]
    assert started is not None
    assert started["result"]["structuredContent"]["poll_after_ms"] == 1_000  # type: ignore[index]
    assert status is not None
    assert status["result"]["structuredContent"]["current_step"] == "search_sources"  # type: ignore[index]
    assert api.calls[0] == (
        "POST",
        "/api/v1/runs",
        {"question": "What changed?", "allowed_domains": [], "use_web": True},
    )


@pytest.mark.asyncio
async def test_mcp_rejects_unapproved_network_and_unready_results() -> None:
    api = FakeApi()
    protocol = McpProtocol(api)  # type: ignore[arg-type]
    blocked = await protocol.handle(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "research_start", "arguments": {"question": "Q", "use_web": False}},
        }
    )
    api.result_status = "running"
    not_ready = await protocol.handle(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "research_result",
                "arguments": {"run_id": "run-1", "max_evidence_items": MAX_EVIDENCE_ITEMS},
            },
        }
    )

    assert blocked is not None
    assert blocked["result"]["structuredContent"]["error"]["code"] == "NETWORK_NOT_AUTHORIZED"  # type: ignore[index]
    assert not_ready is not None
    assert not_ready["result"]["structuredContent"]["error"]["code"] == "RUN_NOT_READY"  # type: ignore[index]
    assert not_ready["result"]["isError"] is True  # type: ignore[index]


def test_mcp_api_base_url_is_loopback_only() -> None:
    assert validate_local_api_base_url("http://127.0.0.1:8000/") == "http://127.0.0.1:8000"
    with pytest.raises(ValueError):
        validate_local_api_base_url("https://example.com")
