#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
backend="$repo_root/backend"
venv="$backend/.venv"

command -v python3.12 >/dev/null 2>&1 || {
  echo "Python 3.12 was not found." >&2
  exit 1
}

python3.12 -m venv "$venv"
"$venv/bin/python" -m pip install --upgrade pip
"$venv/bin/python" -m pip install -e "$backend[test]" --constraint "$backend/requirements.lock"
cd "$backend"
"$venv/bin/python" -m ruff check .
"$venv/bin/python" -m pytest
