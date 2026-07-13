#!/usr/bin/env sh
set -eu

root=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
python=${GROUNDED_SEEK_PYTHON:-"$root/backend/.venv/bin/python"}

if ! command -v "$python" >/dev/null 2>&1; then
  echo "Missing GroundedSeek Python interpreter: $python" >&2
  exit 1
fi

responses=$(printf '%s\n' \
  '{"jsonrpc":"2.0","id":1,"method":"initialize"}' \
  '{"jsonrpc":"2.0","id":2,"method":"tools/list"}' | \
  "$python" -m app.mcp_server)

printf '%s\n' "$responses" | grep -q '"name": "grounded-seek"'
printf '%s\n' "$responses" | grep -q '"research_start"'
echo "GroundedSeek MCP stdio smoke test passed."
