# backend/tests/test_policy_percall.py
from supervision.policy import Policy

def test_percall_cfg_tightens_without_mutating_global():
    p = Policy({"maxAutoAllowSeverity": "critical"})        # global: very permissive
    verdict = {"decision": "allow", "severity": "high", "confidence": 0.9}
    assert p.arbitrate(verdict).action == "allow"           # global allows high
    strict = p.arbitrate(verdict, config={"maxAutoAllowSeverity": "low"})
    assert strict.action == "deny" and strict.adjusted      # per-call tightened
    assert strict.review_priority == "urgent"
    assert p.config["maxAutoAllowSeverity"] == "critical"   # global untouched
