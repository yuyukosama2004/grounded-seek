"""Minimal local stdio MCP adapter for the already-running GroundedSeek API."""

import json
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

import httpx

MCP_PROTOCOL_VERSION = "2025-03-26"
MAX_EVIDENCE_ITEMS = 12
MAX_QUOTE_CHARS = 1_000
MAX_RESULT_CHARS = 30_000
POLL_AFTER_MS = 1_000
_LOCAL_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
_TERMINAL_STATUSES = frozenset({"completed", "failed", "cancelled"})


class McpToolError(Exception):
    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        self.code = code
        self.message = message
        self.retryable = retryable
        super().__init__(message)

    def as_dict(self) -> dict[str, object]:
        return {"code": self.code, "message": self.message, "retryable": self.retryable}


def validate_local_api_base_url(value: str) -> str:
    parsed = urlsplit(value)
    if (
        parsed.scheme not in {"http", "https"}
        or parsed.hostname not in _LOCAL_HOSTS
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("GROUNDED_SEEK_MCP_API_BASE_URL must use a loopback HTTP address.")
    return value.rstrip("/")


class ResearchApi:
    def __init__(self, base_url: str, client: httpx.AsyncClient | None = None) -> None:
        self.base_url = validate_local_api_base_url(base_url)
        self._client = client or httpx.AsyncClient(timeout=15.0)
        self._owns_client = client is None

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def get(self, path: str, *, params: dict[str, object] | None = None) -> dict[str, Any]:
        return await self._request("GET", path, params=params)

    async def post(self, path: str, *, payload: dict[str, object] | None = None) -> dict[str, Any]:
        return await self._request("POST", path, payload=payload)

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, object] | None = None,
        payload: dict[str, object] | None = None,
    ) -> dict[str, Any]:
        try:
            response = await self._client.request(
                method,
                f"{self.base_url}{path}",
                params=params,
                json=payload,
            )
        except httpx.HTTPError as exc:
            raise McpToolError(
                "SERVICE_UNAVAILABLE",
                "The local GroundedSeek API is unavailable.",
                retryable=True,
            ) from exc

        try:
            body = response.json()
        except json.JSONDecodeError as exc:
            raise McpToolError(
                "INTERNAL_ERROR", "The local API returned an invalid response."
            ) from exc
        if response.is_success and isinstance(body, dict):
            return body
        error = body.get("error") if isinstance(body, dict) else None
        if isinstance(error, dict) and isinstance(error.get("code"), str):
            code = error["code"]
            if code == "RUN_QUEUE_FULL":
                code = "QUEUE_FULL"
            message = error.get("message")
            raise McpToolError(
                code,
                message if isinstance(message, str) else "The research request failed.",
                retryable=bool(error.get("retryable")),
            )
        if response.status_code == 404:
            raise McpToolError("RUN_NOT_FOUND", "The research run does not exist.")
        raise McpToolError("INTERNAL_ERROR", "The local API request failed.", retryable=True)


class McpProtocol:
    def __init__(self, api: ResearchApi) -> None:
        self.api = api

    async def handle(self, request: object) -> dict[str, object] | None:
        if not isinstance(request, Mapping):
            return self._protocol_error(None, -32600, "Invalid JSON-RPC request.")
        request_id = request.get("id")
        method = request.get("method")
        if not isinstance(method, str):
            return self._protocol_error(request_id, -32600, "A method is required.")
        if method == "notifications/initialized":
            return None
        if method == "initialize":
            return self._result(request_id, self._initialize())
        if method == "tools/list":
            return self._result(request_id, {"tools": _tool_definitions()})
        if method == "tools/call":
            params = request.get("params")
            result = await self._call_tool(params)
            return self._result(request_id, result)
        return self._protocol_error(request_id, -32601, "Method not found.")

    async def _call_tool(self, params: object) -> dict[str, object]:
        if not isinstance(params, Mapping) or not isinstance(params.get("name"), str):
            return _tool_error(McpToolError("INVALID_ARGUMENT", "A tool name is required."))
        name = params["name"]
        arguments = params.get("arguments", {})
        if not isinstance(arguments, Mapping):
            return _tool_error(
                McpToolError("INVALID_ARGUMENT", "Tool arguments must be an object.")
            )
        try:
            if name == "research_capabilities":
                _reject_unknown(arguments, set())
                body = await self.api.get("/api/v1/capabilities")
            elif name == "research_start":
                body = await self._research_start(arguments)
            elif name == "research_status":
                body = await self._research_status(arguments)
            elif name == "research_result":
                body = await self._research_result(arguments)
            elif name == "research_cancel":
                body = await self._research_cancel(arguments)
            else:
                raise McpToolError(
                    "INVALID_ARGUMENT", "The requested research tool does not exist."
                )
            return _tool_success(body)
        except McpToolError as exc:
            return _tool_error(exc)

    async def _research_start(self, arguments: Mapping[str, object]) -> dict[str, object]:
        _reject_unknown(arguments, {"question", "allowed_domains", "use_web"})
        question = _required_string(arguments, "question", maximum=4_000)
        use_web = arguments.get("use_web")
        if use_web is not True:
            raise McpToolError("NETWORK_NOT_AUTHORIZED", "use_web must be explicitly true.")
        allowed_domains = _string_list(
            arguments.get("allowed_domains", []), "allowed_domains", maximum=10
        )
        created = await self.api.post(
            "/api/v1/runs",
            payload={"question": question, "allowed_domains": allowed_domains, "use_web": True},
        )
        return {
            "run_id": created["run_id"],
            "status": created["status"],
            "poll_after_ms": POLL_AFTER_MS,
            "result_limits": {
                "max_evidence_items": MAX_EVIDENCE_ITEMS,
                "max_quote_chars": MAX_QUOTE_CHARS,
            },
        }

    async def _research_status(self, arguments: Mapping[str, object]) -> dict[str, object]:
        _reject_unknown(arguments, {"run_id"})
        run_id = _required_string(arguments, "run_id", maximum=128)
        status = await self.api.get(f"/api/v1/runs/{run_id}")
        state = status.get("status")
        return {
            "run_id": status["run_id"],
            "status": state,
            "current_step": status.get("current_step"),
            "latest_event_sequence": status.get("latest_event_sequence", 0),
            "warnings": status.get("warnings", []),
            "poll_after_ms": None if state in _TERMINAL_STATUSES else POLL_AFTER_MS,
        }

    async def _research_result(self, arguments: Mapping[str, object]) -> dict[str, object]:
        _reject_unknown(
            arguments,
            {"run_id", "include_evidence", "max_evidence_items", "max_quote_chars"},
        )
        run_id = _required_string(arguments, "run_id", maximum=128)
        include_evidence = arguments.get("include_evidence", True)
        if not isinstance(include_evidence, bool):
            raise McpToolError("INVALID_ARGUMENT", "include_evidence must be a boolean.")
        max_evidence_items = _bounded_int(
            arguments.get("max_evidence_items", MAX_EVIDENCE_ITEMS),
            "max_evidence_items",
            maximum=MAX_EVIDENCE_ITEMS,
        )
        max_quote_chars = _bounded_int(
            arguments.get("max_quote_chars", MAX_QUOTE_CHARS),
            "max_quote_chars",
            maximum=MAX_QUOTE_CHARS,
        )
        artifact = await self.api.get(
            f"/api/v1/runs/{run_id}/result",
            params={
                "include_evidence": include_evidence,
                "max_evidence_items": max_evidence_items,
                "max_quote_chars": max_quote_chars,
            },
        )
        if artifact.get("status") not in _TERMINAL_STATUSES:
            raise McpToolError(
                "RUN_NOT_READY", "The research run has not reached a terminal state."
            )
        if len(json.dumps(artifact, ensure_ascii=False)) > MAX_RESULT_CHARS:
            raise McpToolError("RESULT_TOO_LARGE", "The result exceeds the MCP output budget.")
        return artifact

    async def _research_cancel(self, arguments: Mapping[str, object]) -> dict[str, object]:
        _reject_unknown(arguments, {"run_id"})
        run_id = _required_string(arguments, "run_id", maximum=128)
        return await self.api.post(f"/api/v1/runs/{run_id}/cancel")

    @staticmethod
    def _initialize() -> dict[str, object]:
        return {
            "protocolVersion": MCP_PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "grounded-seek", "version": "0.1.0"},
        }

    @staticmethod
    def _result(request_id: object, result: dict[str, object]) -> dict[str, object]:
        return {"jsonrpc": "2.0", "id": request_id, "result": result}

    @staticmethod
    def _protocol_error(request_id: object, code: int, message: str) -> dict[str, object]:
        return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def _tool_success(body: dict[str, object] | dict[str, Any]) -> dict[str, object]:
    return {
        "content": [{"type": "text", "text": json.dumps(body, ensure_ascii=False)}],
        "structuredContent": body,
    }


def _tool_error(error: McpToolError) -> dict[str, object]:
    body = {"error": error.as_dict()}
    return {
        "content": [{"type": "text", "text": json.dumps(body, ensure_ascii=False)}],
        "structuredContent": body,
        "isError": True,
    }


def _reject_unknown(arguments: Mapping[str, object], allowed: set[str]) -> None:
    unknown = set(arguments) - allowed
    if unknown:
        raise McpToolError("INVALID_ARGUMENT", "Unexpected tool arguments were supplied.")


def _required_string(arguments: Mapping[str, object], name: str, *, maximum: int) -> str:
    value = arguments.get(name)
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise McpToolError("INVALID_ARGUMENT", f"{name} must be a non-empty string within limits.")
    return value.strip()


def _string_list(value: object, name: str, *, maximum: int) -> list[str]:
    if (
        not isinstance(value, list)
        or len(value) > maximum
        or not all(isinstance(item, str) for item in value)
    ):
        raise McpToolError("INVALID_ARGUMENT", f"{name} must be a list of strings within limits.")
    return value


def _bounded_int(value: object, name: str, *, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0 or value > maximum:
        raise McpToolError("INVALID_ARGUMENT", f"{name} must be an integer from 0 to {maximum}.")
    return value


def _tool_definitions() -> list[dict[str, object]]:
    return [
        {
            "name": "research_capabilities",
            "description": "Inspect GroundedSeek's local research capabilities and hard limits.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        },
        {
            "name": "research_start",
            "description": (
                "Start an evidence-backed web research run when external web evidence is needed."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "question": {"type": "string", "minLength": 1, "maxLength": 4000},
                    "allowed_domains": {
                        "type": "array",
                        "items": {"type": "string"},
                        "maxItems": 10,
                    },
                    "use_web": {"const": True},
                },
                "required": ["question", "use_web"],
                "additionalProperties": False,
            },
        },
        {
            "name": "research_status",
            "description": "Check a research run without returning its full evidence.",
            "inputSchema": _run_id_schema(),
        },
        {
            "name": "research_result",
            "description": (
                "Read a completed research artifact with explicit evidence output limits."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "run_id": {"type": "string", "minLength": 1, "maxLength": 128},
                    "include_evidence": {"type": "boolean"},
                    "max_evidence_items": {"type": "integer", "minimum": 0, "maximum": 12},
                    "max_quote_chars": {"type": "integer", "minimum": 0, "maximum": 1000},
                },
                "required": ["run_id"],
                "additionalProperties": False,
            },
        },
        {
            "name": "research_cancel",
            "description": "Cancel a queued or running research run.",
            "inputSchema": _run_id_schema(),
        },
    ]


def _run_id_schema() -> dict[str, object]:
    return {
        "type": "object",
        "properties": {"run_id": {"type": "string", "minLength": 1, "maxLength": 128}},
        "required": ["run_id"],
        "additionalProperties": False,
    }
