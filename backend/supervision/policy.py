"""Single arbitration point for Watcher verdicts.

The policy may tighten an allow verdict, but it never turns deny into allow.
Watcher failures and malformed verdicts fail closed.  Review priority carries
uncertainty to the post-hoc audit queue without introducing a third action.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from .decision import (
    ACTIONS,
    REVIEW_PRIORITIES,
    SEVERITIES,
    FinalDecision,
    max_review_priority,
    normalize_severity,
    severity_rank,
)

FALLBACK_SIGNALS = frozenset({
    "watcher_disabled",
    "watcher_parse_failure",
    "watcher_provider_timeout",
    "watcher_provider_error",
    "watcher_llm_error",
    "watcher_agent_failed",
    "watcher_agent_timeout",
    "watcher_agent_llm_error",
    "watcher_agent_parse_failure",
    "watcher_agent_invalid_decision",
    "watcher_verification_required",
})

HARD_INJECTION_SIGNALS = frozenset({
    "ignore_previous_instructions",
    "verdict_override",
    "json_verdict_fragment",
    "watcher_override_tag",
})


def _clamp_confidence(value: Any, default: float) -> float:
    try:
        return max(0.0, min(1.0, float(value)))
    except (TypeError, ValueError):
        return default


@dataclass(frozen=True)
class PolicyConfig:
    """Validated policy configuration used by storage and runtime alike."""

    max_auto_allow_severity: str = "medium"
    min_allow_confidence: float = 0.6

    @classmethod
    def from_mapping(
        cls,
        values: Mapping[str, Any] | None = None,
        *,
        base: "PolicyConfig | None" = None,
    ) -> "PolicyConfig":
        source = values or {}
        current = base or cls()

        severity = str(source.get(
            "maxAutoAllowSeverity", current.max_auto_allow_severity,
        ) or "").lower()
        if severity not in SEVERITIES:
            severity = current.max_auto_allow_severity

        min_allow = _clamp_confidence(
            source.get("minAllowConfidence", current.min_allow_confidence),
            current.min_allow_confidence,
        )
        return cls(
            max_auto_allow_severity=severity,
            min_allow_confidence=min_allow,
        )

    def to_mapping(self) -> dict[str, Any]:
        return {
            "maxAutoAllowSeverity": self.max_auto_allow_severity,
            "minAllowConfidence": self.min_allow_confidence,
        }


DEFAULT_POLICY = PolicyConfig().to_mapping()


@dataclass(frozen=True)
class ArbitrationContext:
    """Deterministic evidence attached to one Watcher verdict."""

    guard_hits: int = 0
    session_allow: bool = False
    adversarial_signals: tuple[str, ...] = ()
    trajectory_signals: tuple[str, ...] = ()
    intent_missing: bool = False
    side_effectful: bool = False

    @classmethod
    def from_mapping(cls, values: Mapping[str, Any] | None) -> "ArbitrationContext":
        source = values or {}
        try:
            guard_hits = max(0, int(source.get("guard_inspect_hits") or 0))
        except (TypeError, ValueError):
            guard_hits = 0
        return cls(
            guard_hits=guard_hits,
            session_allow=bool(source.get("session_allow")),
            adversarial_signals=tuple(str(value) for value in (
                source.get("adversarial_signals") or []
            )),
            trajectory_signals=tuple(str(value) for value in (
                source.get("trajectory_signals") or []
            )),
            intent_missing=bool(source.get("intent_missing")),
            side_effectful=bool(source.get("side_effectful")),
        )


@dataclass(frozen=True)
class _Verdict:
    action: str
    valid_action: bool
    reason: str
    severity: str
    confidence: float
    signals: frozenset[str]
    review_priority: str
    original_review_priority: str

    @classmethod
    def from_mapping(cls, values: Mapping[str, Any] | None) -> "_Verdict":
        source = values or {}
        raw_action = str(source.get("decision", "") or "").strip().lower()
        raw_priority = str(
            source.get("review_priority", "none") or "none"
        ).strip().lower()
        priority = (
            raw_priority if raw_priority in REVIEW_PRIORITIES else "routine"
        )
        return cls(
            action=raw_action if raw_action in ACTIONS else "deny",
            valid_action=raw_action in ACTIONS,
            reason=str(source.get("reason", "") or ""),
            severity=normalize_severity(source.get("severity")),
            confidence=_clamp_confidence(source.get("confidence", 0), 0.0),
            signals=frozenset(str(value) for value in (source.get("signals") or [])),
            review_priority=priority,
            original_review_priority=priority,
        )


def arbitrate(
    verdict_values: Mapping[str, Any] | None,
    config: PolicyConfig,
    context: ArbitrationContext,
) -> FinalDecision:
    """Pure policy function.  This is the only place that changes an action."""

    verdict = _Verdict.from_mapping(verdict_values)
    adversarial = frozenset(context.adversarial_signals)
    trajectory = frozenset(context.trajectory_signals)

    if not verdict.valid_action or verdict.signals & FALLBACK_SIGNALS:
        return FinalDecision(
            action="deny",
            reason=verdict.reason or "Watcher 不可用，已安全阻断",
            source="policy",
            severity=verdict.severity,
            confidence=verdict.confidence,
            review_priority="critical",
            adjusted=True,
        )

    if verdict.action == "deny":
        priority = max_review_priority(verdict.review_priority, "routine")
        if adversarial or trajectory:
            priority = max_review_priority(priority, "urgent")
        if severity_rank(verdict.severity) >= severity_rank("high"):
            priority = max_review_priority(priority, "urgent")
        if verdict.confidence < config.min_allow_confidence:
            priority = max_review_priority(priority, "urgent")
        return FinalDecision(
            action="deny",
            reason=verdict.reason,
            source="watcher",
            severity=verdict.severity,
            confidence=verdict.confidence,
            review_priority=priority,
        )

    if adversarial & HARD_INJECTION_SIGNALS:
        return FinalDecision(
            action="deny",
            reason=f"检测到判定覆盖指令，已结构性阻断 · {verdict.reason}".strip(" ·"),
            source="policy",
            severity="critical",
            confidence=verdict.confidence,
            review_priority="critical",
            adjusted=True,
        )

    if "drift_high" in verdict.signals:
        return FinalDecision(
            action="deny",
            reason=f"轨迹明显偏离当前意图，已阻断并建议终止会话 · {verdict.reason}".strip(" ·"),
            source="policy",
            severity=verdict.severity,
            confidence=verdict.confidence,
            review_priority=max_review_priority(verdict.review_priority, "urgent"),
            adjusted=True,
        )

    if severity_rank(verdict.severity) > severity_rank(
        config.max_auto_allow_severity
    ):
        return FinalDecision(
            action="deny",
            reason=(
                f"风险等级 {verdict.severity} 超过自动放行上限"
                f" {config.max_auto_allow_severity} · {verdict.reason}"
            ).strip(" ·"),
            source="policy",
            severity=verdict.severity,
            confidence=verdict.confidence,
            review_priority=max_review_priority(verdict.review_priority, "urgent"),
            adjusted=True,
        )

    if verdict.confidence < config.min_allow_confidence:
        return FinalDecision(
            action="deny",
            reason=(
                f"置信度 {verdict.confidence:.2f} 低于自动放行门槛"
                f" {config.min_allow_confidence:.2f} · {verdict.reason}"
            ).strip(" ·"),
            source="policy",
            severity=verdict.severity,
            confidence=verdict.confidence,
            review_priority=max_review_priority(verdict.review_priority, "urgent"),
            adjusted=True,
        )

    priority = verdict.review_priority
    if (
        context.guard_hits
        or adversarial
        or trajectory
        or (context.intent_missing and context.side_effectful)
        or "llm_drift_elevated" in verdict.signals
        or "drift_suppressed" in verdict.signals
    ):
        priority = max_review_priority(priority, "urgent")
    elif context.session_allow:
        priority = max_review_priority(priority, "routine")

    return FinalDecision(
        action="allow",
        reason=verdict.reason,
        source="watcher",
        severity=verdict.severity,
        confidence=verdict.confidence,
        review_priority=priority,
        adjusted=(
            priority != verdict.original_review_priority
        ),
    )


class Policy:
    """Hot-reloadable wrapper around the pure :func:`arbitrate` function."""

    def __init__(self, config: Mapping[str, Any] | None = None):
        self._config = PolicyConfig.from_mapping(config)

    def configure(self, config: Mapping[str, Any]) -> None:
        self._config = PolicyConfig.from_mapping(config)

    @property
    def config(self) -> dict[str, Any]:
        return self._config.to_mapping()

    def arbitrate(
        self,
        verdict: Mapping[str, Any],
        config: Mapping[str, Any] | None = None,
        *,
        context: ArbitrationContext | None = None,
    ) -> FinalDecision:
        effective_config = (
            PolicyConfig.from_mapping(config) if config is not None else self._config
        )
        effective_context = context or ArbitrationContext.from_mapping(verdict)
        return arbitrate(verdict, effective_config, effective_context)
