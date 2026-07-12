"""Run the frozen static-web evaluation subset against a configured local stack."""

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

DATASET_PATH = REPOSITORY_ROOT / "backend" / "tests" / "eval" / "questions.jsonl"


async def evaluate(limit: int | None) -> dict[str, object]:
    records = [
        json.loads(line)
        for line in DATASET_PATH.read_text(encoding="utf-8").splitlines()
        if line
    ]
    static_questions = [record for record in records if record["category"] == "static_web"]
    if limit is not None:
        static_questions = static_questions[:limit]

    service = get_research_service()
    outcomes: list[dict[str, object]] = []
    for record in static_questions:
        try:
            response = await service.answer(
                SearchAnswerRequest(
                    question=record["question"],
                    use_web=True,
                    allowed_domains=record.get("accepted_domains", []),
                )
            )
            outcomes.append(
                {
                    "id": record["id"],
                    "status": response.status,
                    "source_count": len(response.sources),
                }
            )
        except ResearchError as exc:
            outcomes.append(
                {
                    "id": record["id"],
                    "status": "failed",
                    "code": exc.code,
                    "message": str(exc),
                }
            )

    successes = sum(
        outcome["status"] == "completed" and outcome["source_count"] > 0
        for outcome in outcomes
    )
    return {
        "total": len(outcomes),
        "successful": successes,
        "success_rate": successes / len(outcomes) if outcomes else 0.0,
        "outcomes": outcomes,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate the frozen static-web question subset.")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--minimum-success-rate", type=float, default=0.8)
    args = parser.parse_args()

    result = asyncio.run(evaluate(args.limit))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result["success_rate"] < args.minimum_success_rate:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
