"""Entrypoint for the local GroundedSeek stdio MCP server."""

import asyncio
import json
import os
import sys

from app.mcp import McpProtocol, ResearchApi


async def run() -> None:
    base_url = os.environ.get("GROUNDED_SEEK_MCP_API_BASE_URL", "http://127.0.0.1:8000")
    try:
        api = ResearchApi(base_url)
    except ValueError:
        print("GroundedSeek MCP requires a loopback API base URL.", file=sys.stderr)
        raise SystemExit(2) from None
    protocol = McpProtocol(api)
    try:
        while line := await asyncio.to_thread(sys.stdin.readline):
            try:
                response = await protocol.handle(json.loads(line))
            except json.JSONDecodeError:
                response = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": "Parse error."},
                }
            if response is not None:
                print(json.dumps(response, ensure_ascii=False), flush=True)
    finally:
        await api.close()


if __name__ == "__main__":
    asyncio.run(run())
