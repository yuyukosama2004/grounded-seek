"""Print the local prerequisites captured by the phase-0 baseline."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY_ROOT / "backend"))

from app.diagnostics import collect_diagnostics  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Inspect local GPU and Ollama readiness.")
    parser.add_argument(
        "--ollama-base-url",
        default=os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434"),
        help="Ollama API base URL (default: %(default)s)",
    )
    args = parser.parse_args()

    print(json.dumps(collect_diagnostics(args.ollama_base_url), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
