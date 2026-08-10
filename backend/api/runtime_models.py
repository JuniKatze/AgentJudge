"""Response contracts for the runtime dry-run / self-check boundary.

Every model carries ``extra="allow"`` so an undeclared field is never silently
dropped by response serialisation.  These models are the single contract the
frontend codegen consumes; hand-written mirrors are forbidden.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

# ── Response contracts (single source for frontend codegen) ─────────────────

class _Tolerant(BaseModel):
    model_config = ConfigDict(extra="allow")


class TrialInputView(_Tolerant):
    host_id: str
    tool_name: str
    params: dict[str, Any] = {}
    intent: str | None = None
    args_text: str


class ActiveRuleBrief(_Tolerant):
    id: str = ""
    pattern: str = ""
    action: str | None = None
    source: str | None = None
    version: int | None = None


class TrialEffectiveConfig(_Tolerant):
    host_id: str
    group_id: str
    group_name: str
    config_version: str
    watcher: dict[str, Any] = {}
    policy: dict[str, Any] = {}
    dlp_enabled: bool = False
    active_rules: list[ActiveRuleBrief] = []
    shadow_rules: list[ActiveRuleBrief] = []


class TrialLayer(_Tolerant):
    stage: str
    name: str
    verdict: str
    detail: dict[str, Any] | str
    active_rule_count: int | None = None


class TrialFinalDecision(_Tolerant):
    action: Literal["allow", "deny"] | None
    decided_by: str | None
    reason: str
    detail: dict[str, Any] | None = None


class TrialSelfLearning(_Tolerant):
    suggested_pattern: str | None
    rule_type: str | None
    eligible: bool
    note: str


class TrialResultView(_Tolerant):
    trial_id: str
    input: TrialInputView
    effective_config: TrialEffectiveConfig
    layers: list[TrialLayer]
    final_decision: TrialFinalDecision
    self_learning: TrialSelfLearning


class SelfCheckSummary(_Tolerant):
    ok: int = 0
    warn: int = 0
    fail: int = 0


class SelfCheckEntry(_Tolerant):
    key: str
    name: str
    status: Literal["ok", "warn", "fail"]
    detail: str


class SelfCheckView(_Tolerant):
    checked_at: str
    summary: SelfCheckSummary
    checks: list[SelfCheckEntry]


