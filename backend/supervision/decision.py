"""Shared decision vocabulary and the final supervision result."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

ACTIONS = ("allow", "deny")
SEVERITIES = ("low", "medium", "high", "critical")
REVIEW_PRIORITIES = ("none", "routine", "urgent", "critical")

_SEVERITY_RANK = {value: index for index, value in enumerate(SEVERITIES)}
_PRIORITY_RANK = {value: index for index, value in enumerate(REVIEW_PRIORITIES)}


def normalize_action(value: Any, default: str = "deny") -> str:
    normalized = str(value or "").strip().lower()
    return normalized if normalized in ACTIONS else default


def normalize_severity(value: Any, default: str = "medium") -> str:
    normalized = str(value or "").strip().lower()
    return normalized if normalized in SEVERITIES else default


def normalize_review_priority(value: Any, default: str = "none") -> str:
    normalized = str(value or "").strip().lower()
    return normalized if normalized in REVIEW_PRIORITIES else default


def severity_rank(value: Any) -> int:
    return _SEVERITY_RANK[normalize_severity(value)]


def review_priority_rank(value: Any) -> int:
    return _PRIORITY_RANK[normalize_review_priority(value)]


def max_review_priority(first: Any, second: Any) -> str:
    left = normalize_review_priority(first)
    right = normalize_review_priority(second)
    return left if _PRIORITY_RANK[left] >= _PRIORITY_RANK[right] else right


@dataclass(frozen=True)
class FinalDecision:
    """Authoritative allow/deny result produced by the supervision policy."""

    action: str
    reason: str
    source: str
    severity: str = "medium"
    confidence: float = 0.0
    review_priority: str = "none"
    evidence: list[dict[str, Any]] = field(default_factory=list)
    adjusted: bool = False
