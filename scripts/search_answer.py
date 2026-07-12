"""Run the stage-1 static-web research pipeline from the command line."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY_ROOT / "backend"))

from app.main import get_research_service  # noqa: E402
from app.schemas import SearchAnswerRequest  # noqa: E402
from app.service import ResearchError  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Search the web and answer from static-page evidence.")
    parser.add_argument("question")
    args = parser.parse_args()

    try:
        response = asyncio.run(
            get_research_service().answer(SearchAnswerRequest(question=args.question, use_web=True))
        )
    except ResearchError as exc:
        print(json.dumps({"status": "failed", "code": exc.code, "message": str(exc)}), file=sys.stderr)
        raise SystemExit(1) from exc
    print(json.dumps(response.model_dump(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
