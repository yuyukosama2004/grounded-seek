from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .adapters import AdapterError, FixtureRunAdapter, GroundedSeekHttpAdapter
from .loader import DatasetError, load_dataset
from .metrics import aggregate, evaluate_case, evaluate_gates
from .report import write_report

BACKEND_ROOT = Path(__file__).resolve().parents[2]
ENV_PATTERN = re.compile(r"\$\{([A-Z_][A-Z0-9_]*)(?::-(.*?))?\}")


def run(config_path: Path) -> int:
    try:
        config = _load_config(config_path)
        cases, dataset_hash = load_dataset(BACKEND_ROOT / config["dataset"]["path"])
        return asyncio.run(_run(config, cases, dataset_hash))
    except (AdapterError, DatasetError, OSError, ValueError) as exception:
        print(f"configuration error: {exception}")
        return 1


async def _run(
    config: dict[str, Any],
    cases: list,
    dataset_hash: str,
) -> int:
    adapter_config = config["adapter"]
    base_url = str(adapter_config["base_url"])
    adapter = (
        FixtureRunAdapter(BACKEND_ROOT / base_url.removeprefix("fixture://"))
        if base_url.startswith("fixture://")
        else GroundedSeekHttpAdapter(adapter_config)
    )
    started_at = datetime.now(UTC)
    try:
        results = [await adapter.execute(case) for case in cases]
    finally:
        if isinstance(adapter, FixtureRunAdapter):
            adapter.close()

    evaluations = [
        evaluate_case(case, result)
        for case, result in zip(cases, results, strict=True)
    ]
    metrics = aggregate(evaluations)
    gates = evaluate_gates(metrics, config["gates"])
    completed = sum(result.status == "completed" for result in results)
    completion_rate = completed / len(cases)
    retryable_error_rate = (
        sum(
            bool(
                result.error
                and result.error.get("retryable")
            )
            for result in results
        )
        / len(cases)
    )
    policy = config["execution_policy"]
    untrusted = (
        completion_rate < float(policy["min_completion_rate"])
        or retryable_error_rate > float(policy["max_retryable_error_rate"])
    )
    quality_failed = any(
        gate["status"] == "fail" and gate["severity"] == "error"
        for gate in gates
    )
    gate_status = "untrusted" if untrusted else ("fail" if quality_failed else "pass")
    report = {
        "schema_version": "1",
        "run": {
            "project_name": config["project"]["name"],
            "revision": config["project"]["revision"],
            "dataset_hash": dataset_hash,
            "config_hash": _hash(config),
            "started_at": started_at.isoformat(),
            "completed_at": datetime.now(UTC).isoformat(),
        },
        "summary": {
            "gate": gate_status,
            "total_cases": len(cases),
            "completed_cases": completed,
            "completion_rate": completion_rate,
            "retryable_error_rate": retryable_error_rate,
            "metrics": metrics,
        },
        "gates": gates,
        "cases": [
            {
                "case_id": case.case_id,
                "case_hash": case.case_hash,
                "status": result.status,
                "observed_outcome": evaluation.observed_outcome,
                "metrics": evaluation.metrics,
                "failures": list(evaluation.failures),
                "error": result.error,
            }
            for case, result, evaluation in zip(
                cases,
                results,
                evaluations,
                strict=True,
            )
        ],
    }
    output_dir = BACKEND_ROOT / config["report"]["output_dir"]
    write_report(report, output_dir)
    print(
        f"Eval42 {gate_status}: {completed}/{len(cases)} cases completed; "
        f"reports written to {output_dir}"
    )
    if untrusted:
        return 3
    if quality_failed:
        return 2
    return 0


def _load_config(path: Path) -> dict[str, Any]:
    config = json.loads(path.read_text(encoding="utf-8"))
    config = _expand(config)
    required = {
        "schema_version",
        "project",
        "dataset",
        "adapter",
        "execution_policy",
        "gates",
        "report",
    }
    missing = sorted(required - config.keys())
    if missing:
        raise ValueError("config is missing fields: " + ", ".join(missing))
    if config["schema_version"] != "1":
        raise ValueError("only config schema_version 1 is supported")
    return config


def _expand(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _expand(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_expand(item) for item in value]
    if not isinstance(value, str):
        return value

    def replace(match: re.Match[str]) -> str:
        name, default = match.groups()
        if name in os.environ:
            return os.environ[name]
        if default is not None:
            return default
        raise ValueError(f"required environment variable is missing: {name}")

    return ENV_PATTERN.sub(replace, value)


def _hash(value: Any) -> str:
    canonical = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(canonical).hexdigest()
