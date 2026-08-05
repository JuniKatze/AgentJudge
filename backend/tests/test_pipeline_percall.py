# backend/tests/test_pipeline_percall.py — v2 二态:确定性 ask 进 PreContext,
# watcher agent 裁决,policy 只收紧,review_priority 入审计队列,不再产生实时 ask。
import asyncio, json
from supervision.pipeline import ApprovalPipeline


class _Hub:
    async def broadcast(self, *_a, **_k): pass
    count = 1


class _Cluster:
    def __init__(self): self.sent = []; self.direct = []
    async def send_decision_to_pointer(self, *a): self.sent.append(a)
    async def send_to_host(self, *a, **k): self.direct.append((a, k))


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
        return {
            "decision": "allow", "reason": "ok", "reasoning": "",
            "severity": "low", "confidence": 0.9, "signals": [],
            "review_priority": "none",
        }


class _Policy:
    def __init__(self): self.cfg = None
    def arbitrate(self, verdict, cfg=None):
        from supervision.decision import Decision
        self.cfg = cfg
        return Decision(action="allow", reason="ok", source="watcher")


def _request(tool_call_id="t1", **extra):
    payload = {
        "type": "approval_request", "toolCallId": tool_call_id,
        "sessionId": "s", "toolName": "bash", "params": {"command": "ls"},
    }
    payload.update(extra)
    return json.dumps(payload)


def test_effective_group_config_is_threaded_to_engines():
    rules, dlp, watcher, policy, cluster = _Rules(), _Dlp(), _Watcher(), _Policy(), _Cluster()
    p = ApprovalPipeline(_Hub(), watcher, cluster, rules, policy, dlp=dlp)
    p.set_host_resolver(lambda hid: {
        "watcher": {"enabled": True, "model": "deepseek-reasoner"},
        "policy": {"maxAutoAllowSeverity": "low"},
        "dlp": {"enabled": True, "trustedHosts": ["x.com"]},
        "rules_disabled": {"etc-shadow"}, "rules_added": [{"id": "h1", "pattern": "z"}],
    })
    asyncio.run(p.handle_message("host-A", "A", _request(
        approvalTimeoutMs=120_000,
    )))
    assert rules.seen["disabled"] == {"etc-shadow"}
    assert rules.seen["extra"] == [{"id": "h1", "pattern": "z"}]
    assert dlp.cfg == {"enabled": True, "trustedHosts": ["x.com"]}
    assert watcher.kw["model"] == "deepseek-reasoner" and watcher.kw["enabled"] is True
    assert 0 < watcher.kw["timeout"] <= 15
    assert watcher.kw["precontext"] is not None and watcher.kw["tools"] is not None
    assert policy.cfg == {"maxAutoAllowSeverity": "low"}


def test_policy_tightened_deny_broadcasts_final_action_and_review_priority():
    class _RecordingHub:
        count = 1
        def __init__(self): self.events = []
        async def broadcast(self, payload): self.events.append(payload)

    class _TightPolicy:
        def arbitrate(self, _verdict, cfg=None):
            from supervision.decision import Decision
            return Decision(
                action="deny", reason="severity above ceiling",
                source="policy", adjusted=True, review_priority="urgent",
            )

    async def go():
        hub = _RecordingHub()
        pipeline = ApprovalPipeline(
            hub, _Watcher(), _Cluster(), _Rules(), _TightPolicy(), dlp=_Dlp()
        )
        await pipeline.handle_message("host-A", "A", _request("policy-deny"))
        resolved = [
            event for event in hub.events
            if event.get("type") == "approval_resolved"
        ][-1]
        assert resolved["decision"] == "deny"
        assert resolved["watcherDecision"] == "allow"
        assert resolved["adjusted"] is True
        assert resolved["reviewPriority"] == "urgent"
        assert not await pipeline.has_pending()

    asyncio.run(go())


def test_legacy_ask_policy_is_fail_closed_to_deny():
    class _AskPolicy:
        def arbitrate(self, _verdict, cfg=None):
            from supervision.decision import Decision
            return Decision(action="ask", reason="review", source="watcher")

    async def go():
        cluster = _Cluster()
        pipeline = ApprovalPipeline(
            _Hub(), _Watcher(), cluster, _Rules(), _AskPolicy(), dlp=_Dlp()
        )
        await pipeline.handle_message("host-A", "A", _request("legacy-ask"))
        assert cluster.sent[-1][2] == "deny"
        assert not await pipeline.has_pending()

    asyncio.run(go())


class _FailAudit:
    async def record(self, _record):
        raise RuntimeError("database unavailable")


def test_allow_becomes_deny_when_audit_cannot_commit():
    cluster = _Cluster()
    pipeline = ApprovalPipeline(
        _Hub(), _Watcher(), cluster, _Rules(), _Policy(), dlp=_Dlp(), audit=_FailAudit()
    )
    asyncio.run(pipeline.handle_message("host-A", "A", _request("audit-fail")))
    assert cluster.sent[-1][2] == "deny"
    assert "fail-closed" in cluster.sent[-1][3]


def test_allowlist_allow_becomes_deny_when_audit_cannot_commit():
    cluster = _Cluster()
    pipeline = ApprovalPipeline(
        _Hub(), _Watcher(), cluster, _Rules(), _Policy(), dlp=_Dlp(), audit=_FailAudit()
    )
    pipeline.set_allowlist([
        {"tool": "bash", "pattern": r"^echo safe$", "reason": "known safe"},
    ])
    asyncio.run(pipeline.handle_message("host-A", "A", json.dumps({
        "type": "approval_request", "toolCallId": "allowlist-audit-fail",
        "sessionId": "s", "toolName": "bash", "params": {"command": "echo safe"},
    })))
    assert cluster.sent[-1][2] == "deny"
    assert "fail-closed" in cluster.sent[-1][3]


def test_unknown_pointer_protocol_is_not_processed():
    cluster = _Cluster()
    pipeline = ApprovalPipeline(_Hub(), _Watcher(), cluster, _Rules(), _Policy(), dlp=_Dlp())
    asyncio.run(pipeline.handle_message("host-A", "A", json.dumps({
        "protocolVersion": 99, "type": "approval_request",
        "toolCallId": "future", "toolName": "bash", "params": {"command": "echo safe"},
    })))
    assert cluster.sent == []


def test_deterministic_rule_ask_goes_to_watcher_with_precontext():
    class _Hit:
        def __init__(self):
            self.rule_id = "r-ask"; self.pattern = r"^ls$"
            self.action = "ask"; self.severity = "high"
            self.reason = "需要复核"; self.source = "builtin"; self.version = 1

    class _AskRules(_Rules):
        def check(self, tool, args, disabled_ids=None, extra_rules=None):
            self.seen["disabled"] = disabled_ids; self.seen["extra"] = extra_rules
            return _Hit()

    class _AllowWatcher(_Watcher):
        async def evaluate(self, **kw):
            self.kw = kw
            return {
                "decision": "allow", "reason": "ok", "reasoning": "",
                "severity": "low", "confidence": 0.9, "signals": [],
                "review_priority": "none",
            }

    async def go():
        rules = _AskRules()
        watcher = _AllowWatcher()
        cluster = _Cluster()
        pipeline = ApprovalPipeline(
            _Hub(), watcher, cluster, rules, _Policy(), dlp=_Dlp()
        )
        await pipeline.handle_message("host-A", "A", _request("rule-ask"))
        pc = watcher.kw["precontext"]
        assert len(pc.rules_ask_hits) == 1
        assert pc.rules_ask_hits[0]["rule_id"] == "r-ask"
        # watcher 判 allow,但守卫亮灯 → policy 地板至少 urgent。
        from supervision.policy import Policy
        d = Policy().arbitrate({
            "decision": "allow", "severity": "low", "confidence": 0.9,
            "signals": [], "review_priority": "none",
            "guard_ask_hits": pc.guard_hit_count(),
        })
        assert d.action == "allow" and d.review_priority == "urgent"

    asyncio.run(go())


def test_agent_failure_fails_closed_without_pending():
    class _FailingWatcher:
        async def evaluate(self, **_kw):
            return {
                "decision": "deny", "reason": "agent timeout",
                "reasoning": "", "severity": "medium", "confidence": 0.0,
                "signals": ["watcher_agent_failed", "watcher_agent_timeout"],
                "review_priority": "critical",
            }

    async def go():
        from supervision.policy import Policy
        cluster = _Cluster()
        pipeline = ApprovalPipeline(
            _Hub(), _FailingWatcher(), cluster, _Rules(), Policy(), dlp=_Dlp()
        )
        pipeline.set_drain_grace(0)
        await pipeline.handle_message("host-A", "A", _request("agent-fail"))
        await asyncio.wait_for(pipeline._drain_task, timeout=1) if pipeline._drain_task else None
        assert cluster.sent[-1][2] == "deny"
        assert not await pipeline.has_pending()

    asyncio.run(go())


def test_no_pending_after_normal_flow_and_drain_is_noop():
    async def go():
        pipeline = ApprovalPipeline(
            _Hub(), _Watcher(), _Cluster(), _Rules(), _Policy(), dlp=_Dlp()
        )
        await pipeline.handle_message("host-A", "A", _request("normal"))
        assert not await pipeline.has_pending()
        await pipeline.drain_on_no_viewers()
        assert not await pipeline.has_pending()

    asyncio.run(go())


def test_pointer_timeout_without_pending_is_noop():
    async def go():
        cluster = _Cluster()
        pipeline = ApprovalPipeline(
            _Hub(), _Watcher(), cluster, _Rules(), _Policy(), dlp=_Dlp()
        )
        await pipeline.handle_message("host-A", "A", _request("no-pending"))
        ok = await pipeline.resolve_pointer_timeout("host-A", "no-pending")
        assert ok is False

    asyncio.run(go())


def test_operator_decision_is_bound_to_request_host():
    async def go():
        cluster = _Cluster()
        pipeline = ApprovalPipeline(
            _Hub(), _Watcher(), cluster, _Rules(), _Policy(), dlp=_Dlp()
        )
        # 直接 seed 一条 pending(v2 正常流程不再产生;兼容旧前端路径)。
        await pipeline._pending_asks.add("bound", {
            "host_id": "trusted-host", "session_id": "s", "tool_name": "bash",
            "args": '{"command":"ls"}', "severity": "medium", "confidence": 0.8,
            "tool_call_id": "bound",
        })
        assert await pipeline.resolve_operator_decision("bound", "allow", "local-dashboard")
        assert cluster.sent[-1][0] == "trusted-host"
        assert cluster.sent[-1][1] == "bound"
        assert cluster.sent[-1][2] == "allow"

    asyncio.run(go())


def test_unconfirmed_allow_is_reported_as_delivery_uncertainty_not_fake_deny():
    class _UnconfirmedCluster(_Cluster):
        async def send_decision_to_pointer(self, *args):
            self.sent.append(args)
            return {
                "acknowledged": False, "applied": False,
                "decisionId": "d1", "reason": "ack_timeout",
            }

    class _RecordingHub:
        count = 1
        def __init__(self): self.events = []
        async def broadcast(self, payload): self.events.append(payload)

    async def go():
        hub = _RecordingHub()
        pipeline = ApprovalPipeline(
            hub, _Watcher(), _UnconfirmedCluster(), _Rules(), _Policy(), dlp=_Dlp()
        )
        await pipeline.handle_message("host-A", "A", _request("uncertain"))
        resolved = [e for e in hub.events if e.get("type") == "approval_resolved"][-1]
        assert resolved["decision"] == "allow"
        assert resolved["deliveryAcknowledged"] is False
        assert resolved["deliveryApplied"] is False
        assert resolved["deliveryReason"] == "ack_timeout"

    asyncio.run(go())
