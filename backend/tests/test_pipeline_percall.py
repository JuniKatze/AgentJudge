# backend/tests/test_pipeline_percall.py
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
        return {"decision": "allow", "reason": "ok", "reasoning": "", "severity": "low",
                "confidence": 0.9, "signals": []}
class _Policy:
    def __init__(self): self.cfg = None
    def arbitrate(self, verdict, cfg=None):
        from supervision.decision import Decision
        self.cfg = cfg; return Decision(action="allow", reason="ok", source="watcher")

def test_effective_group_config_is_threaded_to_engines():
    rules, dlp, watcher, policy, cluster = _Rules(), _Dlp(), _Watcher(), _Policy(), _Cluster()
    p = ApprovalPipeline(_Hub(), watcher, cluster, rules, policy, dlp=dlp)
    p.set_host_resolver(lambda hid: {
        "watcher": {"enabled": True, "model": "deepseek-reasoner"},
        "policy": {"maxAutoAllowSeverity": "low"},
        "dlp": {"enabled": True, "trustedHosts": ["x.com"]},
        "rules_disabled": {"etc-shadow"}, "rules_added": [{"id": "h1", "pattern": "z"}],
    })
    msg = json.dumps({"type": "approval_request", "toolCallId": "t1", "sessionId": "s",
                      "approvalTimeoutMs": 120_000,
                      "toolName": "bash", "params": {"command": "ls"}})
    asyncio.run(p.handle_message("host-A", "A", msg))
    assert rules.seen["disabled"] == {"etc-shadow"}
    assert rules.seen["extra"] == [{"id": "h1", "pattern": "z"}]
    assert dlp.cfg == {"enabled": True, "trustedHosts": ["x.com"]}
    assert watcher.kw["model"] == "deepseek-reasoner" and watcher.kw["enabled"] is True
    assert 0 < watcher.kw["timeout"] <= 15
    assert policy.cfg == {"maxAutoAllowSeverity": "low"}


def test_policy_adjusted_ask_broadcasts_final_action_not_raw_watcher_action():
    class _RecordingHub:
        count = 1
        def __init__(self): self.events = []
        async def broadcast(self, payload): self.events.append(payload)

    class _AskPolicy:
        def arbitrate(self, _verdict, cfg=None):
            from supervision.decision import Decision
            return Decision(
                action="ask", reason="risk threshold requires review",
                source="policy", adjusted=True, ask_level="high",
            )

    async def go():
        hub = _RecordingHub()
        pipeline = ApprovalPipeline(
            hub, _Watcher(), _Cluster(), _Rules(), _AskPolicy(), dlp=_Dlp()
        )
        await pipeline.handle_message("host-A", "A", json.dumps({
            "type": "approval_request", "toolCallId": "policy-ask", "sessionId": "s",
            "toolName": "bash", "params": {"command": "ls"},
        }))
        analysis = [
            event for event in hub.events
            if event.get("type") == "approval_analysis"
        ][-1]["llm_analysis"]
        assert analysis["decision"] == "ask"
        assert analysis["watcherDecision"] == "allow"
        assert analysis["policyAdjusted"] is True
        assert await pipeline.has_pending()

    asyncio.run(go())


def test_final_ask_opens_a_separate_operator_window():
    class _RecordingHub:
        count = 1
        def __init__(self): self.events = []
        async def broadcast(self, payload): self.events.append(payload)

    class _WindowCluster(_Cluster):
        async def open_operator_window(self, host_id, tool_call_id, timeout_seconds):
            self.direct.append((host_id, tool_call_id, timeout_seconds))
            return {
                "acknowledged": True, "applied": True,
                "timeoutMs": 60_000, "deadlineAt": "2026-07-28T13:00:00Z",
            }

    class _AskPolicy:
        def arbitrate(self, _verdict, cfg=None):
            from supervision.decision import Decision
            return Decision(action="ask", reason="review", source="watcher")

    async def go():
        hub = _RecordingHub()
        cluster = _WindowCluster()
        pipeline = ApprovalPipeline(
            hub, _Watcher(), cluster, _Rules(), _AskPolicy(), dlp=_Dlp()
        )
        await pipeline.handle_message("host-A", "A", json.dumps({
            "type": "approval_request", "toolCallId": "windowed", "sessionId": "s",
            "toolName": "bash", "params": {"command": "ls"},
        }))

        assert cluster.direct == [("host-A", "windowed", 60.0)]
        analysis = [e for e in hub.events if e.get("type") == "approval_analysis"][-1]
        assert analysis["operatorWindowExtended"] is True
        assert analysis["operatorTimeoutSeconds"] == 60
        assert analysis["operatorDeadlineAt"] == "2026-07-28T13:00:00Z"
        pending = await pipeline._pending_asks.get("windowed")
        assert 58 <= pending["_deadline_mono"] - asyncio.get_running_loop().time() <= 60

    asyncio.run(go())


class _FailAudit:
    async def record(self, _record):
        raise RuntimeError("database unavailable")


def test_allow_becomes_deny_when_audit_cannot_commit():
    cluster = _Cluster()
    pipeline = ApprovalPipeline(
        _Hub(), _Watcher(), cluster, _Rules(), _Policy(), dlp=_Dlp(), audit=_FailAudit()
    )
    msg = json.dumps({
        "protocolVersion": 1,
        "type": "approval_request",
        "toolCallId": "audit-fail",
        "sessionId": "s",
        "toolName": "bash",
        "params": {"command": "echo safe"},
    })
    asyncio.run(pipeline.handle_message("host-A", "A", msg))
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
    msg = json.dumps({
        "protocolVersion": 1,
        "type": "approval_request",
        "toolCallId": "allowlist-audit-fail",
        "sessionId": "s",
        "toolName": "bash",
        "params": {"command": "echo safe"},
    })
    asyncio.run(pipeline.handle_message("host-A", "A", msg))
    assert cluster.sent[-1][2] == "deny"
    assert "fail-closed" in cluster.sent[-1][3]


def test_unknown_pointer_protocol_is_not_processed():
    cluster = _Cluster()
    pipeline = ApprovalPipeline(_Hub(), _Watcher(), cluster, _Rules(), _Policy(), dlp=_Dlp())
    msg = json.dumps({
        "protocolVersion": 99,
        "type": "approval_request",
        "toolCallId": "future",
        "toolName": "bash",
        "params": {"command": "echo safe"},
    })
    asyncio.run(pipeline.handle_message("host-A", "A", msg))
    assert cluster.sent == []


def test_ask_created_without_viewer_starts_fail_closed_grace_timer():
    class _NoViewerHub:
        count = 0
        async def broadcast(self, *_a, **_k): pass

    class _AskWatcher:
        async def evaluate(self, **_kw):
            return {
                "decision": "ask", "reason": "review", "reasoning": "",
                "severity": "medium", "confidence": 0.0, "signals": [],
            }

    class _AskPolicy:
        def arbitrate(self, _verdict, cfg=None):
            from supervision.decision import Decision
            return Decision(action="ask", reason="review", source="watcher")

    async def go():
        cluster = _Cluster()
        pipeline = ApprovalPipeline(
            _NoViewerHub(), _AskWatcher(), cluster, _Rules(), _AskPolicy(), dlp=_Dlp()
        )
        pipeline.set_drain_grace(0)
        msg = json.dumps({
            "type": "approval_request", "toolCallId": "no-viewer", "sessionId": "s",
            "toolName": "bash", "params": {"command": "ls"},
        })
        await pipeline.handle_message("host-A", "A", msg)
        await asyncio.wait_for(pipeline._drain_task, timeout=1)
        assert cluster.sent[-1][0] == "host-A"
        assert cluster.sent[-1][1] == "no-viewer"
        assert cluster.sent[-1][2] == "deny"
        assert not await pipeline.has_pending()

    asyncio.run(go())


def test_intentional_logout_uses_distinct_immediate_fail_closed_reason():
    class _RecordingHub:
        count = 1
        def __init__(self): self.events = []
        async def broadcast(self, payload): self.events.append(payload)

    class _AskWatcher:
        async def evaluate(self, **_kw):
            return {
                "decision": "ask", "reason": "review", "reasoning": "",
                "severity": "medium", "confidence": 0.0, "signals": [],
            }

    class _AskPolicy:
        def arbitrate(self, _verdict, cfg=None):
            from supervision.decision import Decision
            return Decision(action="ask", reason="review", source="watcher")

    async def go():
        hub = _RecordingHub()
        cluster = _Cluster()
        pipeline = ApprovalPipeline(
            hub, _AskWatcher(), cluster, _Rules(), _AskPolicy(), dlp=_Dlp()
        )
        await pipeline.handle_message("host-A", "A", json.dumps({
            "type": "approval_request", "toolCallId": "logout-pending", "sessionId": "s",
            "toolName": "bash", "params": {"command": "ls"},
        }))
        await pipeline.drain_on_no_viewers(
            reason="管理员主动退出 — 无人审核，fail-closed 自动拒绝",
            decided_by="operator_logout",
        )

        resolved = [event for event in hub.events if event.get("type") == "approval_resolved"][-1]
        assert resolved["decidedBy"] == "operator_logout"
        assert "主动退出" in resolved["reason"]
        assert cluster.sent[-1][2] == "deny"
        assert not await pipeline.has_pending()

    asyncio.run(go())


def test_pointer_timeout_resolves_backend_pending_state():
    class _RecordingHub:
        count = 1
        def __init__(self): self.events = []
        async def broadcast(self, payload): self.events.append(payload)

    class _AskWatcher:
        async def evaluate(self, **_kw):
            return {
                "decision": "ask", "reason": "review", "reasoning": "",
                "severity": "medium", "confidence": 0.0, "signals": ["watcher_disabled"],
            }

    class _AskPolicy:
        def arbitrate(self, _verdict, cfg=None):
            from supervision.decision import Decision
            return Decision(action="ask", reason="review", source="policy")

    async def go():
        hub = _RecordingHub()
        pipeline = ApprovalPipeline(
            hub, _AskWatcher(), _Cluster(), _Rules(), _AskPolicy(), dlp=_Dlp()
        )
        request = json.dumps({
            "type": "approval_request", "toolCallId": "expires", "sessionId": "s",
            "toolName": "bash", "params": {"command": "ls"},
        })
        await pipeline.handle_message("host-A", "A", request)
        assert await pipeline.has_pending()

        timeout = json.dumps({
            "type": "approval_timeout", "toolCallId": "expires", "reason": "timed out",
        })
        await pipeline.handle_message("host-A", "A", timeout)

        assert not await pipeline.has_pending()
        resolved = [event for event in hub.events if event.get("type") == "approval_resolved"]
        assert resolved[-1]["decision"] == "deny"
        assert resolved[-1]["decidedBy"] == "pointer_timeout"
        assert resolved[-1]["durationMs"] is not None

    asyncio.run(go())


def test_operator_decision_is_bound_to_request_host():
    class _AskWatcher:
        async def evaluate(self, **_kw):
            return {
                "decision": "ask", "reason": "review", "reasoning": "",
                "severity": "medium", "confidence": 0.8, "signals": [],
            }

    class _AskPolicy:
        def arbitrate(self, _verdict, cfg=None):
            from supervision.decision import Decision
            return Decision(action="ask", reason="review", source="watcher")

    async def go():
        cluster = _Cluster()
        pipeline = ApprovalPipeline(
            _Hub(), _AskWatcher(), cluster, _Rules(), _AskPolicy(), dlp=_Dlp()
        )
        await pipeline.handle_message("trusted-host", "A", json.dumps({
            "type": "approval_request", "toolCallId": "bound", "sessionId": "s",
            "toolName": "bash", "params": {"command": "ls"},
        }))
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
        await pipeline.handle_message("host-A", "A", json.dumps({
            "type": "approval_request", "toolCallId": "uncertain", "sessionId": "s",
            "toolName": "bash", "params": {"command": "ls"},
        }))
        resolved = [e for e in hub.events if e.get("type") == "approval_resolved"][-1]
        assert resolved["decision"] == "allow"
        assert resolved["deliveryAcknowledged"] is False
        assert resolved["deliveryApplied"] is False
        assert resolved["deliveryReason"] == "ack_timeout"

    asyncio.run(go())


def test_backend_deadline_delivers_terminal_deny_to_pointer():
    class _AskWatcher:
        async def evaluate(self, **_kw):
            return {
                "decision": "ask", "reason": "review", "reasoning": "",
                "severity": "medium", "confidence": 0.8, "signals": [],
            }

    class _AskPolicy:
        def arbitrate(self, _verdict, cfg=None):
            from supervision.decision import Decision
            return Decision(action="ask", reason="review", source="watcher")

    async def go():
        cluster = _Cluster()
        pipeline = ApprovalPipeline(
            _Hub(), _AskWatcher(), cluster, _Rules(), _AskPolicy(), dlp=_Dlp()
        )
        await pipeline.handle_message("host-A", "A", json.dumps({
            "type": "approval_request", "toolCallId": "deadline", "sessionId": "s",
            "approvalTimeoutMs": 1_000,
            "toolName": "bash", "params": {"command": "ls"},
        }))
        await asyncio.sleep(0.2)
        assert not await pipeline.has_pending()
        assert cluster.sent[-1][0:3] == ("host-A", "deadline", "deny")

    asyncio.run(go())
