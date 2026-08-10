"""Response contracts for the governed-rule boundary.

Every model carries ``extra="allow"`` so an undeclared column is never silently
dropped by response serialisation.  These models are the single contract the
frontend codegen consumes; hand-written mirrors are forbidden.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict


class _Tolerant(BaseModel):
    model_config = ConfigDict(extra="allow")


class RuleRow(_Tolerant):
    """An active/retired rule row (rules_active + normalisation)."""

    id: str
    pattern: str
    source: str = ""
    reason: str = ""
    confidence: float = 0.0
    rule_type: str = ""
    created_at: str = ""
    name: str = ""
    tool_selector: str = ""
    action: str = ""
    severity: str = ""
    scope_type: str = ""
    scope_id: str = ""
    mandatory: bool = False
    status: str = ""
    version: int | None = None
    evidence: list[Any] = []
    reviewed_by: str = ""
    updated_at: str = ""
    origin: str = ""
    created_by: str = ""
    expires_at: str | None = None


class RuleCandidateRow(_Tolerant):
    """A candidate/shadow/rejected row (rule_candidates + normalisation)."""

    id: str
    pattern: str
    source_tool: str = ""
    reason: str = ""
    confidence: float = 0.0
    rule_type: str = ""
    created_at: str = ""
    status: str = ""
    host_id: str = ""
    origin_group_id: str = ""
    suggested_scope_type: str = ""
    suggested_scope_id: str = ""
    action: str = ""
    severity: str = ""
    evidence: list[Any] = []
    shadow_hits: int = 0
    false_positives: int = 0
    support_count: int = 0
    reviewed_by: str = ""
    updated_at: str = ""
    origin: str = ""
    created_by: str = ""
    advice: dict[str, Any] | None = None
    explanation: dict[str, Any] | None = None


class RulesBundleView(_Tolerant):
    builtin: list[RuleRow]
    active: list[RuleRow]
    pending: list[RuleCandidateRow]
    candidate: list[RuleCandidateRow]
    shadow: list[RuleCandidateRow]
    rejected: list[RuleCandidateRow]
    retired: list[RuleRow]


class ReplayView(_Tolerant):
    status: str = ""
    note: str = ""
    sampled: int = 0
    scanned: int | None = None
    matched: int = 0
    ratio: float = 0.0
    by_tool: dict[str, int] = {}


class RuleApprovalResultView(RuleRow):
    replay: ReplayView | None = None
    advice: dict[str, Any] | None = None


class RuleExceptionRow(_Tolerant):
    id: int | None = None
    rule_id: int | None = None
    scope_type: str = ""
    scope_id: str = ""
    reason: str = ""
    expires_at: str | None = None
    created_by: str = ""
    created_at: str = ""
    revoked_at: str | None = None


class RuleExceptionListView(_Tolerant):
    exceptions: list[RuleExceptionRow]


class RuleVersionRow(_Tolerant):
    version: int | None = None
    pattern: str = ""
    source_tool: str = ""
    action: str = ""
    severity: str = ""
    reason: str = ""
    created_at: str = ""
    created_by: str = ""
    status: str = ""


class RuleVersionListView(_Tolerant):
    versions: list[RuleVersionRow]
