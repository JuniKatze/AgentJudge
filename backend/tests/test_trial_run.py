"""单事件策略试运行（DESIGN §15 第 5 项）测试。"""

import json

import server
from supervision.pipeline import ApprovalPipeline


class _Hub:
    count = 1

    def __init__(self):
        self.events = []

    async def broadcast(self, event):
        self.events.append(event)


class _Cluster:
    async def send_decision_to_pointer(self, *args, **kwargs):
        return {"acknowledged": True, "applied": True, "reason": "test"}

    async def open_operator_window(self, *args, **kwargs):
        return {"acknowledged": True, "applied": True,
                "timeoutMs": 60_000, "deadlineAt": "2030-01-01T00:00:00Z"}


class _WatcherAllow:
    async def evaluate(self, session_id, tool_name, args, intent, **kwargs):
        return {"decision": "allow", "reason": "ok", "reasoning": "",
                "severity": "low", "confidence": 0.9, "signals": [],
                "suggested_pattern": None, "suggested_rule_type": None}


class _WatcherDeny:
    async def evaluate(self, session_id, tool_name, args, intent, **kwargs):
        return {"decision": "deny", "reason": "危险调用", "reasoning": "",
                "severity": "high", "confidence": 0.95, "signals": ["risk"],
                "suggested_pattern": r"cat\s+/etc/shadow",
                "suggested_rule_type": "static"}


class _Rules:
    def __init__(self, hit=None, shadow=None):
        self._hit = hit
        self._shadow = shadow

    def check(self, *args, **kwargs):
        return self._hit

    def check_shadow(self, *args, **kwargs):
        return self._shadow


class _RuleHit:
    rule_id = "r1"
    pattern = r"cat\s+/etc/shadow"
    source = "builtin"
    reason = "读取口令哈希"
    action = "deny"
    severity = "high"
    mandatory = False
    version = 1


class _PassThroughPolicy:
    def arbitrate(self, verdict, cfg=None):
        from supervision.decision import Decision
        return Decision(
            action=verdict.get("decision", "allow"),
            reason=str(verdict.get("reason") or "policy ok"),
            source="watcher",
        )


class _NoHitDlp:
    def inspect(self, *args, **kwargs):
        return None


class _NoHitContractGuard:
    def check_permission(self, *args, **kwargs):
        return None

    def check_obligation(self, *args, **kwargs):
        return None


def _make_pipeline(rules_hit=None, watcher=None, honeytoken=None):
    watcher = watcher or _WatcherAllow()
    return ApprovalPipeline(
        _Hub(), watcher, _Cluster(), _Rules(rules_hit), _PassThroughPolicy(),
        dlp=_NoHitDlp(),
        host_resolver=lambda _host: {
            "group_id": "g1", "group_name": "生产",
            "config_version": "3:2",
            "watcher": {"enabled": True, "model": "m1", "timeout": 15},
            "policy": {"ask": "high"}, "dlp": {"enabled": True},
            "rules_disabled": set(), "rules_added": [], "shadow_rules": [],
        },
        contract_guard=_NoHitContractGuard(),
        honeytokens=honeytoken,
    )


async def test_full_chain_layers_and_no_side_effects():
    pipeline = _make_pipeline()
    result = await pipeline.simulate_event(
        "host-A", "bash", {"command": "ls"}, include_watcher=True
    )
    stages = [layer["stage"] for layer in result["layers"]]
    assert stages == [
        "honeytoken", "scanner", "rules", "contract", "dataflow",
        "watcher", "policy",
    ]
    assert result["final_decision"]["action"] == "allow"
    assert result["final_decision"]["decided_by"] == "watcher"
    assert result["effective_config"]["config_version"] == "3:2"
    assert result["effective_config"]["watcher"]["model"] == "m1"
    assert result["input"]["args_text"] == '{"command": "ls"}'
    assert pipeline._hub.events == []          # 无广播
    assert not pipeline.has_pending            # 无人审批登记


async def test_rules_deny_is_decisive_even_if_watcher_allows():
    """地板原则：确定性拦截不被后续 Watcher/策略放宽，但后续层照常展示。"""
    pipeline = _make_pipeline(rules_hit=_RuleHit(), watcher=_WatcherAllow())
    result = await pipeline.simulate_event(
        "host-A", "bash", {"command": "cat /etc/shadow"}
    )
    assert result["final_decision"]["action"] == "deny"
    assert result["final_decision"]["decided_by"] == "rules"
    rules_layer = next(l for l in result["layers"] if l["stage"] == "rules")
    assert rules_layer["verdict"] == "deny"
    assert rules_layer["detail"]["id"] == "r1"
    watcher_layer = next(l for l in result["layers"] if l["stage"] == "watcher")
    assert watcher_layer["verdict"] == "allow"


async def test_watcher_suggestion_reported_without_enqueue():
    pipeline = _make_pipeline(watcher=_WatcherDeny())
    result = await pipeline.simulate_event(
        "host-A", "bash", {"command": "cat /etc/shadow"}
    )
    assert result["final_decision"]["action"] == "deny"
    assert result["final_decision"]["decided_by"] == "watcher"
    assert result["self_learning"]["eligible"] is True
    assert result["self_learning"]["suggested_pattern"] == r"cat\s+/etc/shadow"
    assert pipeline._rules_store is None  # 试运行不触达规则库


async def test_honeytoken_deny_short_circuits():
    class _Honeytoken:
        def check(self, text):
            return "canary-xyz"

    pipeline = _make_pipeline(honeytoken=_Honeytoken())
    result = await pipeline.simulate_event("host-A", "bash", {"command": "ls"})
    assert result["final_decision"]["decided_by"] == "honeytoken"
    assert result["final_decision"]["action"] == "deny"
    honeytoken_layer = result["layers"][0]
    assert honeytoken_layer["verdict"] == "deny"


async def test_skip_watcher_reports_no_final_policy():
    pipeline = _make_pipeline()
    result = await pipeline.simulate_event(
        "host-A", "bash", {"command": "ls"}, include_watcher=False
    )
    stages = [layer["stage"] for layer in result["layers"]]
    assert "watcher" in stages and "policy" not in stages
    watcher_layer = next(l for l in result["layers"] if l["stage"] == "watcher")
    assert watcher_layer["verdict"] == "skipped"
    assert result["final_decision"]["action"] is None


class _FakeRequest:
    def __init__(self, body):
        self._body = body

    async def json(self):
        return self._body


async def test_trial_run_endpoint_returns_layered_result(monkeypatch):
    fake = _make_pipeline()
    old_pipeline = getattr(server._state, "pipeline", None)
    server._state.pipeline = fake
    request = _FakeRequest({
        "host_id": "host-A", "tool_name": "bash",
        "params": {"command": "ls"}, "include_watcher": False,
    })
    try:
        response = await server.trial_run(request)
        payload = json.loads(response.body)
        assert payload["final_decision"]["action"] is None
        assert [layer["stage"] for layer in payload["layers"]] == [
            "honeytoken", "scanner", "rules", "contract", "dataflow", "watcher",
        ]
    finally:
        if old_pipeline is not None:
            server._state.pipeline = old_pipeline
        else:
            delattr(server._state, "pipeline")


async def test_trial_run_endpoint_rejects_missing_tool(monkeypatch):
    fake = _make_pipeline()
    old_pipeline = getattr(server._state, "pipeline", None)
    server._state.pipeline = fake
    request = _FakeRequest({"host_id": "host-A", "params": {}})
    try:
        try:
            await server.trial_run(request)
        except Exception as exc:
            assert getattr(exc, "status_code", None) == 400
        else:
            raise AssertionError("expected 400 for missing tool_name")
    finally:
        if old_pipeline is not None:
            server._state.pipeline = old_pipeline
        else:
            delattr(server._state, "pipeline")
