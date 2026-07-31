from supervision.policy import DEFAULT_POLICY, Policy


def verdict(decision, severity="low", confidence=0.9, reason="r", signals=None):
    return {
        "decision": decision,
        "severity": severity,
        "confidence": confidence,
        "reason": reason,
        "signals": signals or [],
    }


# ── Pass-through cases (verdict clears thresholds) ──

def test_allow_passes_when_low_severity_high_confidence():
    d = Policy().arbitrate(verdict("allow", "low", 0.9))
    assert d.action == "allow" and d.source == "watcher" and not d.adjusted


def test_ask_passes_through():
    d = Policy().arbitrate(verdict("ask", "medium", 0.5))
    assert d.action == "ask" and d.source == "watcher" and not d.adjusted


def test_deny_passes_through():
    d = Policy().arbitrate(verdict("deny", "critical", 0.95))
    assert d.action == "deny" and d.source == "watcher" and not d.adjusted


# ── 可收紧: allow tightened to ask ──

def test_allow_upgraded_when_severity_too_high():
    # default maxAutoAllowSeverity = low; medium > low → ask
    d = Policy().arbitrate(verdict("allow", "medium", 0.99))
    assert d.action == "ask" and d.source == "policy" and d.adjusted


def test_allow_upgraded_when_confidence_too_low():
    d = Policy().arbitrate(verdict("allow", "low", 0.3))
    assert d.action == "ask" and d.source == "policy" and d.adjusted


def test_higher_severity_ceiling_lets_allow_through():
    p = Policy({"maxAutoAllowSeverity": "high"})
    assert p.arbitrate(verdict("allow", "high", 0.9)).action == "allow"
    assert p.arbitrate(verdict("allow", "critical", 0.9)).action == "ask"  # still above ceiling


# ── 不可放宽: deny is never softened to allow ──

def test_deny_cannot_become_allow_even_with_loose_config():
    p = Policy({"maxAutoAllowSeverity": "critical", "minAllowConfidence": 0.0})
    d = p.arbitrate(verdict("deny", "low", 0.1))
    assert d.action == "deny"  # config cannot loosen a deny


# ── Low-confidence deny downgrade (opt-in) ──

def test_low_confidence_deny_downgrades_when_enabled():
    p = Policy({"denyDowngrade": True, "denyDowngradeBelow": 0.4})
    d = p.arbitrate(verdict("deny", "high", 0.2))
    assert d.action == "ask" and d.source == "policy" and d.adjusted


def test_deny_downgrade_off_by_default():
    d = Policy().arbitrate(verdict("deny", "high", 0.1))
    assert d.action == "deny"


def test_high_confidence_deny_not_downgraded():
    p = Policy({"denyDowngrade": True, "denyDowngradeBelow": 0.4})
    assert p.arbitrate(verdict("deny", "high", 0.8)).action == "deny"


# ── Fallback when watcher could not produce a verdict ──

def test_fallback_on_watcher_disabled_signal():
    d = Policy().arbitrate(verdict("allow", "low", 0.9, signals=["watcher_disabled"]))
    assert d.action == "ask" and d.source == "policy" and d.adjusted


def test_fallback_on_parse_failure_signal():
    d = Policy().arbitrate(verdict("allow", "low", 0.9, signals=["watcher_parse_failure"]))
    assert d.action == "ask" and d.adjusted


def test_fallback_on_watcher_timeout_signal():
    p = Policy({"fallbackAction": "deny"})
    d = p.arbitrate(verdict("ask", "medium", 0, signals=["watcher_timeout"]))
    assert d.action == "deny" and d.source == "policy" and d.adjusted


def test_fallback_action_is_configurable():
    p = Policy({"fallbackAction": "deny"})
    assert p.arbitrate(verdict("allow", "low", 0.9, signals=["watcher_disabled"])).action == "deny"


def test_unknown_decision_uses_fallback():
    d = Policy().arbitrate(verdict("garbage", "low", 0.9))
    assert d.action == "ask" and d.source == "policy"


# ── Config normalisation / clamping ──

def test_configure_clamps_and_validates():
    p = Policy({
        "maxAutoAllowSeverity": "bogus",
        "minAllowConfidence": 5,
        "fallbackAction": "nope",
        "denyDowngradeBelow": -1,
    })
    c = p.config
    assert c["maxAutoAllowSeverity"] == "low"
    assert c["minAllowConfidence"] == 1.0
    assert c["fallbackAction"] == "ask"
    assert c["denyDowngradeBelow"] == 0.0


def test_default_policy_shape():
    assert set(DEFAULT_POLICY) == {
        "maxAutoAllowSeverity", "minAllowConfidence",
        "fallbackAction", "denyDowngrade", "denyDowngradeBelow",
        "askHighSeverity", "askHighConfidence",
    }


# ── ask_level triage ──

def test_ask_high_severity_high_confidence_is_high():
    d = Policy().arbitrate(verdict("ask", "high", 0.9))
    assert d.action == "ask" and d.ask_level == "high"


def test_ask_low_severity_is_low():
    d = Policy().arbitrate(verdict("ask", "low", 0.9))
    assert d.action == "ask" and d.ask_level == "low"


def test_ask_high_severity_low_confidence_is_low():
    d = Policy().arbitrate(verdict("ask", "high", 0.5))
    assert d.action == "ask" and d.ask_level == "low"


def test_deny_has_empty_ask_level():
    d = Policy().arbitrate(verdict("deny", "critical", 0.95))
    assert d.action == "deny" and d.ask_level == ""


def test_allow_has_empty_ask_level():
    d = Policy().arbitrate(verdict("allow", "low", 0.9))
    assert d.action == "allow" and d.ask_level == ""


def test_allow_tightened_to_ask_inherits_ask_level():
    d = Policy().arbitrate(verdict("allow", "high", 0.9))
    assert d.action == "ask" and d.ask_level == "high"


def test_custom_ask_high_thresholds():
    p = Policy({"askHighSeverity": "critical", "askHighConfidence": 0.95})
    assert p.arbitrate(verdict("ask", "high", 0.9)).ask_level == "low"
    assert p.arbitrate(verdict("ask", "critical", 0.96)).ask_level == "high"
