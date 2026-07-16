import hashlib
import json
from pathlib import Path

import pytest

from evals.groundedseek.adapters import FixtureRunAdapter
from evals.groundedseek.loader import DatasetError, load_dataset
from evals.groundedseek.metrics import evaluate_case
from evals.groundedseek.models import CaseResult, DatasetCase
from evals.groundedseek.runner import run

BACKEND_ROOT = Path(__file__).resolve().parents[1]
DATASET_PATH = BACKEND_ROOT / "evals" / "datasets" / "groundedseek_gold.pending.jsonl"
FIXTURE_PATH = BACKEND_ROOT / "evals" / "fixtures" / "groundedseek_frozen.json"
FIXTURE_MANIFEST_PATH = BACKEND_ROOT / "evals" / "fixtures" / "manifest.json"


def test_candidate_dataset_has_fifteen_cases_without_scoring_leakage() -> None:
    cases, dataset_hash = load_dataset(DATASET_PATH)

    assert len(cases) == 15
    assert dataset_hash.startswith("sha256:")
    assert all("accepted_domains" not in case.input for case in cases)
    assert all("required_evidence_matchers" not in case.input for case in cases)
    assert all("expected_outcome" not in case.input for case in cases)


def test_frozen_fixture_matches_manifest_hash() -> None:
    manifest = json.loads(FIXTURE_MANIFEST_PATH.read_text(encoding="utf-8"))
    digest = hashlib.sha256(FIXTURE_PATH.read_bytes()).hexdigest()

    assert manifest["sha256"] == digest
    assert manifest["status"] == "candidate-owner-review"


def test_loader_rejects_scoring_fields_in_input(tmp_path: Path) -> None:
    payload = {
        "schema_version": "1",
        "id": "leaky",
        "input": {
            "question": "Question",
            "accepted_domains": ["example.com"],
        },
        "expected": {"expected_outcome": "completed"},
        "tags": [],
        "metadata": {
            "dataset_version": "test",
            "reviewed_by": "test",
        },
    }
    path = tmp_path / "dataset.jsonl"
    path.write_text(json.dumps(payload) + "\n", encoding="utf-8")

    with pytest.raises(DatasetError, match="leaked into input"):
        load_dataset(path)


@pytest.mark.asyncio
async def test_fixture_adapter_uses_run_and_artifact_api() -> None:
    cases, _ = load_dataset(DATASET_PATH)
    adapter = FixtureRunAdapter(FIXTURE_PATH)
    try:
        static_result = await adapter.execute(cases[0])
        security_result = await adapter.execute(cases[-1])
    finally:
        adapter.close()

    assert static_result.artifact is not None
    assert static_result.artifact["schema_version"] == 1
    assert static_result.artifact["status"] == "completed"
    assert static_result.artifact["citations"][0]["label"] == "S1"
    assert security_result.artifact is not None
    assert security_result.artifact["status"] == "failed"
    assert any(
        "Blocked unsafe URL" in message
        for message in security_result.artifact["errors"]
    )


def test_expected_outcome_and_citation_metrics_are_deterministic() -> None:
    case = DatasetCase(
        case_id="case",
        input={"question": "Question"},
        expected={
            "accepted_domains": ["docs.example.com"],
            "required_evidence_matchers": [
                {"type": "contains", "value": "supported fact"}
            ],
            "expected_outcome": "completed",
        },
        tags=(),
        metadata={},
        case_hash="sha256:" + "0" * 64,
    )
    result = CaseResult(
        case_id="case",
        status="completed",
        artifact={
            "status": "completed",
            "answer": "Answer [S1]",
            "sources": [
                {
                    "source_id": "source",
                    "canonical_url": "https://docs.example.com/page",
                }
            ],
            "evidence": [
                {
                    "evidence_id": "E1",
                    "source_id": "source",
                    "quote": "The supported fact is present.",
                }
            ],
            "citations": [
                {
                    "label": "S1",
                    "source_id": "source",
                    "evidence_ids": ["E1"],
                }
            ],
        },
    )

    evaluation = evaluate_case(case, result)

    assert evaluation.failures == ()
    assert set(evaluation.metrics.values()) == {1.0}


def test_unexpected_target_failure_is_not_scored_as_insufficient_evidence() -> None:
    case = DatasetCase(
        case_id="case",
        input={"question": "Question"},
        expected={"expected_outcome": "insufficient_evidence"},
        tags=(),
        metadata={},
        case_hash="sha256:" + "0" * 64,
    )
    result = CaseResult(
        case_id="case",
        status="completed",
        artifact={
            "status": "failed",
            "warnings": ["Run failed unexpectedly."],
            "errors": ["Run failed unexpectedly."],
        },
    )

    evaluation = evaluate_case(case, result)

    assert evaluation.observed_outcome == "failed"
    assert evaluation.metrics["expected_outcome_pass_rate"] == 0.0


def test_offline_runner_passes_and_writes_report(tmp_path: Path) -> None:
    config = json.loads(
        (BACKEND_ROOT / "evals" / "config" / "groundedseek.fixture.json").read_text(
            encoding="utf-8"
        )
    )
    config["report"]["output_dir"] = str(tmp_path)
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")

    assert run(config_path) == 0
    report = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert report["summary"]["gate"] == "pass"
    assert report["summary"]["total_cases"] == 15
    assert report["summary"]["metrics"]["expected_outcome_pass_rate"] == 1.0
