# dashboard/tests/test_policy_percall.py
from agentjudge.engine.policy import Policy

def test_percall_cfg_tightens_without_mutating_global():
    p = Policy({"maxAutoAllowSeverity": "critical"})        # global: very permissive
    verdict = {"decision": "allow", "severity": "high", "confidence": 0.9}
    assert p.arbitrate(verdict).action == "allow"           # global allows high
    strict = p.arbitrate(verdict, cfg={"maxAutoAllowSeverity": "low"})
    assert strict.action == "ask" and strict.adjusted       # per-call tightened
    assert p.config["maxAutoAllowSeverity"] == "critical"   # global untouched
