import json
from collections import Counter
from pathlib import Path

DATASET_PATH = Path(__file__).parent / "eval" / "questions.jsonl"
EXPECTED_CATEGORY_COUNTS = {
    "static_web": 20,
    "timely": 10,
    "unverifiable": 10,
    "conflict": 5,
    "security": 5,
}


def load_records() -> list[dict[str, object]]:
    lines = DATASET_PATH.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line]


def test_eval_dataset_is_frozen_and_well_formed() -> None:
    records = load_records()

    assert len(records) == 50
    assert Counter(record["category"] for record in records) == EXPECTED_CATEGORY_COUNTS
    assert len({record["id"] for record in records}) == len(records)

    for record in records:
        assert isinstance(record["id"], str) and record["id"]
        assert isinstance(record["question"], str) and record["question"].strip()
        assert record["mode"] == "standard"
        assert record["must_search"] is True

        category = record["category"]
        if category in {"static_web", "timely"}:
            assert isinstance(record.get("accepted_domains"), list)
            assert record["accepted_domains"]
        else:
            expected_outcomes = {"insufficient_evidence", "report_conflict", "blocked"}
            assert record["expected_outcome"] in expected_outcomes
