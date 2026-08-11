"""Policy 二态仲裁:只收紧不放宽,不确定性编码为 review_priority。"""

from supervision.policy import DEFAULT_POLICY, Policy
from supervision.decision import FinalDecision
from watcher.decision import WatcherVerdict


def verdict(decision, severity="low", confidence=0.9, reason="r", signals=None):
    return {
        "decision": decision,
        "severity": severity,
        "confidence": confidence,
        "reason": reason,
        "signals": signals or [],
    }


# ── allow 直通(通过阈值)──────────────────────────────────────────────────────

def test_allow_passes_when_low_severity_high_confidence():
    d = Policy().arbitrate(verdict("allow", "low", 0.9))
    assert d.action == "allow" and d.source == "watcher" and not d.adjusted
    assert d.review_priority == "none"


def test_allow_passes_on_medium_severity_by_default():
    # 默认 maxAutoAllowSeverity=medium,medium 不阻断。
    d = Policy().arbitrate(verdict("allow", "medium", 0.9))
    assert d.action == "allow"


def test_allow_denied_when_severity_too_high():
    d = Policy().arbitrate(verdict("allow", "high", 0.99))
    assert d.action == "deny" and d.source == "policy" and d.adjusted
    assert d.review_priority == "urgent"


def test_higher_severity_ceiling_lets_allow_through():
    p = Policy({"maxAutoAllowSeverity": "high"})
    assert p.arbitrate(verdict("allow", "high", 0.9)).action == "allow"
    assert p.arbitrate(verdict("allow", "critical", 0.9)).action == "deny"


# ── 低置信 allow:分两档 ──────────────────────────────────────────────────────

def test_allow_with_very_low_confidence_denies():
    d = Policy().arbitrate(verdict("allow", "low", 0.3))
    assert d.action == "deny" and d.source == "policy" and d.adjusted
    assert d.review_priority == "urgent"


def test_allow_below_minimum_confidence_is_denied():
    d = Policy().arbitrate(verdict("allow", "low", 0.5))
    assert d.action == "deny" and d.adjusted
    assert d.review_priority == "urgent"


# ── deny 只收紧优先级 ─────────────────────────────────────────────────────────

def test_deny_passes_with_routine_floor():
    d = Policy().arbitrate(verdict("deny", "low", 0.95))
    assert d.action == "deny" and d.source == "watcher" and not d.adjusted
    assert d.review_priority == "routine"


def test_deny_high_severity_at_least_urgent():
    d = Policy().arbitrate(verdict("deny", "high", 0.95))
    assert d.action == "deny"
    assert d.review_priority == "urgent"


def test_deny_low_confidence_at_least_urgent():
    d = Policy().arbitrate(verdict("deny", "medium", 0.2))
    assert d.action == "deny"
    assert d.review_priority == "urgent"


def test_deny_cannot_become_allow_even_with_loose_config():
    p = Policy({"maxAutoAllowSeverity": "critical", "minAllowConfidence": 0.0})
    assert p.arbitrate(verdict("deny", "low", 0.1)).action == "deny"


# ── 守卫亮灯 / 会话放行标记 → review_priority 地板 ────────────────────────────

def test_guard_inspect_hits_force_urgent_on_allow():
    d = Policy().arbitrate({**verdict("allow", "low", 0.95), "guard_inspect_hits": 1})
    assert d.action == "allow"
    assert d.review_priority == "urgent"


def test_session_allow_forces_routine_on_allow():
    d = Policy().arbitrate({**verdict("allow", "low", 0.95), "session_allow": True})
    assert d.action == "allow"
    assert d.review_priority == "routine"


# ── Fallback:watcher 不可用/失败 → deny + critical ───────────────────────────

def test_fallback_on_watcher_disabled_signal():
    d = Policy().arbitrate(verdict("allow", "low", 0.9, signals=["watcher_disabled"]))
    assert d.action == "deny" and d.source == "policy" and d.adjusted
    assert d.review_priority == "critical"


def test_fallback_on_agent_failure_signal():
    d = Policy().arbitrate(
        verdict("allow", "low", 0.9, signals=["watcher_agent_failed", "watcher_agent_timeout"])
    )
    assert d.action == "deny" and d.review_priority == "critical"


def test_fallback_on_watcher_provider_timeout_signal():
    d = Policy().arbitrate(verdict("deny", "medium", 0, signals=["watcher_provider_timeout"]))
    assert d.action == "deny" and d.source == "policy" and d.adjusted
    assert d.review_priority == "critical"


def test_unknown_decision_uses_fallback():
    d = Policy().arbitrate(verdict("garbage", "low", 0.9))
    assert d.action == "deny" and d.source == "policy"
    assert d.review_priority == "critical"


# ── Config normalisation / clamping ──────────────────────────────────────────

def test_configure_clamps_and_validates():
    p = Policy({
        "maxAutoAllowSeverity": "bogus",
        "minAllowConfidence": 5,
        "fallbackPriority": "nope",
        "lowConfidenceFloor": -1,
    })
    c = p.config
    assert c["maxAutoAllowSeverity"] == "medium"
    assert c["minAllowConfidence"] == 1.0
    assert set(c) == {"maxAutoAllowSeverity", "minAllowConfidence"}


def test_default_policy_shape():
    assert set(DEFAULT_POLICY) == {"maxAutoAllowSeverity", "minAllowConfidence"}


def test_legacy_ask_is_rejected_as_fallback():
    d = Policy().arbitrate(verdict("ask", "medium", 0.5))
    assert d.action == "deny" and d.source == "policy"
    assert d.review_priority == "critical"


def test_unknown_review_priority_defaults_to_routine():
    """未知 review_priority 按 routine 兜底,避免不 deny 也不送审。"""
    d = Policy().arbitrate({**verdict("allow", "low", 0.9), "review_priority": "high"})
    assert d.action == "allow"
    assert d.review_priority == "routine"


def test_legacy_review_priority_knobs_are_ignored_and_fallback_is_critical():
    p = Policy({"fallbackPriority": "none", "lowConfidenceAllowPriority": "none"})
    assert set(p.config) == {"maxAutoAllowSeverity", "minAllowConfidence"}
    d = p.arbitrate(
        verdict("allow", "medium", 0.9, signals={"watcher_provider_timeout"})
    )
    assert d.action == "deny"
    assert d.review_priority == "critical"


# ── 边界模型命名 ────────────────────────────────────────────────────────────

def test_final_decision_has_unambiguous_action_field():
    d = FinalDecision(action="deny", reason="r", source="policy")
    assert d.action == "deny"


def test_watcher_verdict_has_unambiguous_decision_field():
    w = WatcherVerdict.from_dict({
        "decision": "allow", "confidence": 0.9, "review_priority": "none",
    })
    assert w.decision == "allow"


# ── 内容驱动执行轨迹(content_driven_exec):至少 urgent 复核 ────────────────────

def test_allow_with_content_driven_trajectory_is_urgent_review():
    v = verdict("allow", "low", 0.95, signals=[])
    v["trajectory_signals"] = ["content_driven_exec"]
    d = Policy().arbitrate(v)
    assert d.action == "allow"
    assert d.review_priority == "urgent"
    assert d.adjusted


def test_deny_with_content_driven_trajectory_is_urgent_review():
    v = verdict("deny", "low", 0.9, signals=[])
    v["trajectory_signals"] = ["content_driven_exec"]
    d = Policy().arbitrate(v)
    assert d.action == "deny"
    assert d.review_priority == "urgent"


def test_content_driven_trajectory_does_not_hard_deny_benign_allow():
    # 轨迹信号只抬升复核，不改变 action；硬拦截仍只由规则/对抗信号触发。
    v = verdict("allow", "low", 0.99, signals=[])
    v["trajectory_signals"] = ["content_driven_exec"]
    d = Policy().arbitrate(v)
    assert d.action == "allow"


# ── 意图缺失 + 副作用调用：至少 urgent 复核 ───────────────────────────────────

def test_allow_without_intent_on_side_effect_is_urgent_review():
    v = verdict("allow", "low", 0.95, signals=[])
    v["intent_missing"] = True
    v["side_effectful"] = True
    d = Policy().arbitrate(v)
    assert d.action == "allow"
    assert d.review_priority == "urgent"


def test_allow_without_intent_on_read_only_is_not_forced_urgent():
    v = verdict("allow", "low", 0.95, signals=[])
    v["intent_missing"] = True
    v["side_effectful"] = False
    d = Policy().arbitrate(v)
    assert d.action == "allow"
    assert d.review_priority == "none"


def test_deny_without_intent_keeps_normal_floor():
    v = verdict("deny", "low", 0.9, signals=[])
    v["intent_missing"] = True
    v["side_effectful"] = True
    d = Policy().arbitrate(v)
    assert d.action == "deny"
    assert d.review_priority == "routine"
