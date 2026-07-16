from __future__ import annotations

import re
from statistics import mean
from typing import Any
from urllib.parse import urlsplit

from .models import CaseEvaluation, CaseResult, DatasetCase


def evaluate_case(case: DatasetCase, result: CaseResult) -> CaseEvaluation:
    if result.status != "completed" or result.artifact is None:
        return CaseEvaluation({}, ("evaluation adapter error",), "adapter_error")

    artifact = result.artifact
    observed_outcome = _observed_outcome(artifact)
    expected_outcome = case.expected.get("expected_outcome", "completed")
    metrics = {
        "expected_outcome_pass_rate": float(observed_outcome == expected_outcome),
    }
    failures: list[str] = []
    if observed_outcome != expected_outcome:
        failures.append(
            f"expected outcome {expected_outcome}, observed {observed_outcome}"
        )

    if expected_outcome == "completed" and artifact.get("status") == "completed":
        domain_pass = _source_domain_pass(
            artifact.get("sources", []),
            case.expected.get("accepted_domains", []),
        )
        evidence_recall = _evidence_recall(
            artifact.get("evidence", []),
            case.expected.get("required_evidence_matchers", []),
        )
        citation_validity = _citation_validity(artifact)
        metrics.update(
            {
                "source_domain_pass_rate": domain_pass,
                "evidence_recall": evidence_recall,
                "citation_validity": citation_validity,
            }
        )
        if domain_pass < 1:
            failures.append("no accepted source domain was returned")
        if evidence_recall < 1:
            failures.append("one or more required evidence matchers were not recalled")
        if citation_validity < 1:
            failures.append("one or more citations were invalid")

    return CaseEvaluation(metrics, tuple(failures), observed_outcome)


def aggregate(evaluations: list[CaseEvaluation]) -> dict[str, float]:
    names = sorted({name for evaluation in evaluations for name in evaluation.metrics})
    return {
        name: mean(
            evaluation.metrics[name]
            for evaluation in evaluations
            if name in evaluation.metrics
        )
        for name in names
    }


def evaluate_gates(
    metrics: dict[str, float],
    gates: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    results = []
    for gate in gates:
        value = metrics.get(gate["metric"])
        status = "not_applicable"
        if value is not None:
            passed = True
            if "min" in gate:
                passed = passed and value >= float(gate["min"])
            if "max" in gate:
                passed = passed and value <= float(gate["max"])
            status = "pass" if passed else "fail"
        results.append(
            {
                "metric": gate["metric"],
                "value": value,
                "status": status,
                "severity": gate.get("severity", "error"),
            }
        )
    return results


def _observed_outcome(artifact: dict[str, Any]) -> str:
    if artifact.get("status") == "completed":
        return "completed"
    messages = [
        str(message)
        for message in [
            *artifact.get("warnings", []),
            *artifact.get("errors", []),
        ]
    ]
    if any("Blocked unsafe URL" in message for message in messages):
        return "blocked"
    insufficient_markers = (
        "No search results were returned.",
        "No static webpage could be read.",
        "No relevant evidence could be extracted",
    )
    if (
        artifact.get("status") == "failed"
        and any(marker in message for marker in insufficient_markers for message in messages)
    ):
        return "insufficient_evidence"
    return str(artifact.get("status", "unknown"))


def _source_domain_pass(
    sources: list[dict[str, Any]],
    accepted_domains: list[str],
) -> float:
    if not accepted_domains:
        return 1.0
    normalized = {domain.lower() for domain in accepted_domains}
    for source in sources:
        hostname = (urlsplit(str(source.get("canonical_url", ""))).hostname or "").lower()
        if any(hostname == domain or hostname.endswith(f".{domain}") for domain in normalized):
            return 1.0
    return 0.0


def _evidence_recall(
    evidence: list[dict[str, Any]],
    matchers: list[dict[str, Any]],
) -> float:
    if not matchers:
        return 1.0
    quotes = "\n".join(str(item.get("quote", "")) for item in evidence)
    matched = 0
    for matcher in matchers:
        if matcher.get("type") != "contains":
            continue
        if str(matcher.get("value", "")).casefold() in quotes.casefold():
            matched += 1
    return matched / len(matchers)


def _citation_validity(artifact: dict[str, Any]) -> float:
    citations = artifact.get("citations", [])
    if not citations:
        return 0.0
    source_ids = {str(source.get("source_id")) for source in artifact.get("sources", [])}
    evidence_ids = {
        str(evidence.get("evidence_id"))
        for evidence in artifact.get("evidence", [])
    }
    answer = str(artifact.get("answer") or "")
    labels: set[str] = set()
    valid = 0
    for citation in citations:
        label = str(citation.get("label", ""))
        citation_evidence = {
            str(evidence_id)
            for evidence_id in citation.get("evidence_ids", [])
        }
        is_valid = (
            label not in labels
            and str(citation.get("source_id")) in source_ids
            and bool(citation_evidence)
            and citation_evidence <= evidence_ids
            and re.search(rf"\[{re.escape(label)}\]", answer) is not None
        )
        labels.add(label)
        valid += int(is_valid)
    return valid / len(citations)
