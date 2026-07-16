from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class DatasetCase:
    case_id: str
    input: dict[str, Any]
    expected: dict[str, Any]
    tags: tuple[str, ...]
    metadata: dict[str, Any]
    case_hash: str


@dataclass
class CaseResult:
    case_id: str
    status: str
    artifact: dict[str, Any] | None = None
    usage: dict[str, Any] = field(default_factory=dict)
    error: dict[str, Any] | None = None


@dataclass(frozen=True)
class CaseEvaluation:
    metrics: dict[str, float]
    failures: tuple[str, ...]
    observed_outcome: str
