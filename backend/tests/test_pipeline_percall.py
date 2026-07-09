# dashboard/tests/test_pipeline_percall.py
import asyncio, json
from agentjudge.engine.pipeline import ApprovalPipeline

class _Hub:
    async def broadcast(self, *_a, **_k): pass
    count = 1
class _Cluster:
    def __init__(self): self.sent = []
    async def send_decision_to_pointer(self, *a): self.sent.append(a)
    async def send_to_host(self, *a, **k): pass
class _Rules:
    def __init__(self): self.seen = {}
    def check(self, tool, args, disabled_ids=None, extra_rules=None):
        self.seen["disabled"] = disabled_ids; self.seen["extra"] = extra_rules
        return None
class _Dlp:
    def __init__(self): self.cfg = None
    def inspect(self, s, t, a, cfg=None, tool_call_id=""): self.cfg = cfg; return None
    def observe(self, *a, **k): pass
class _Watcher:
    def __init__(self): self.kw = {}
    async def evaluate(self, **kw):
        self.kw = kw
        return {"decision": "allow", "reason": "ok", "reasoning": "", "severity": "low",
                "confidence": 0.9, "signals": []}
class _Policy:
    def __init__(self): self.cfg = None
    def arbitrate(self, verdict, cfg=None):
        from agentjudge.engine.policy import Decision
        self.cfg = cfg; return Decision(action="allow", reason="ok", source="watcher")

def test_per_host_config_is_threaded_to_engines():
    rules, dlp, watcher, policy, cluster = _Rules(), _Dlp(), _Watcher(), _Policy(), _Cluster()
    p = ApprovalPipeline(_Hub(), watcher, cluster, rules, policy, dlp=dlp)
    p.set_host_resolver(lambda hid: {
        "watcher": {"enabled": True, "model": "deepseek-reasoner"},
        "policy": {"maxAutoAllowSeverity": "low"},
        "dlp": {"enabled": True, "trustedHosts": ["x.com"]},
        "rules_disabled": {"etc-shadow"}, "rules_added": [{"id": "h1", "pattern": "z"}],
    })
    msg = json.dumps({"type": "approval_request", "toolCallId": "t1", "sessionId": "s",
                      "toolName": "bash", "params": {"command": "ls"}})
    asyncio.run(p.handle_message("host-A", "A", msg))
    assert rules.seen["disabled"] == {"etc-shadow"}
    assert rules.seen["extra"] == [{"id": "h1", "pattern": "z"}]
    assert dlp.cfg == {"enabled": True, "trustedHosts": ["x.com"]}
    assert watcher.kw["model"] == "deepseek-reasoner" and watcher.kw["enabled"] is True
    assert policy.cfg == {"maxAutoAllowSeverity": "low"}
