# backend/tests/test_approval_version.py
"""事件级版本号(统一事件权威状态):审批生命周期三类广播必须携带单调递增的
version,且终态广播的 version 与 approval_states 权威行一致;/api/events 的
approval_projection 同样暴露 version。"""
import json

import server
from supervision.approval_store import ApprovalStateStore
from supervision.pipeline import ApprovalPipeline


class _Hub:
    count = 1

    def __init__(self):
        self.events = []

    async def broadcast(self, event):
        self.events.append(event)


class _Cluster:
    async def send_decision_to_pointer(
        self, host_id, tool_call_id, decision, reason="", decision_id="",
    ):
        return {
            "acknowledged": True, "applied": True,
            "decisionId": decision_id, "terminalDecision": decision,
        }

    async def open_operator_window(self, host_id, tool_call_id, timeout_seconds):
        return {
            "acknowledged": True, "applied": True,
            "timeoutMs": 60_000, "deadlineAt": "2030-01-01T00:00:00Z",
        }


class _Rules:
    def check(self, *a, **k):
        return None


class _Watcher:
    async def evaluate(self, **kw):
        return {"decision": "allow", "reason": "ok", "reasoning": "",
                "severity": "low", "confidence": 0.9, "signals": []}


class _AllowPolicy:
    def arbitrate(self, verdict, cfg=None, *, context=None):
        from supervision.decision import FinalDecision
        return FinalDecision(action="allow", reason="ok", source="watcher")


class _AskPolicy:
    def arbitrate(self, verdict, cfg=None, *, context=None):
        from supervision.decision import FinalDecision
        return FinalDecision(action="ask", reason="review", source="watcher")


def _request_msg(tool_call_id):
    return json.dumps({
        "type": "approval_request", "toolCallId": tool_call_id, "sessionId": "s",
        "toolName": "bash", "params": {"command": "ls"},
    })


def _lifecycle_events(hub, tool_call_id):
    return [
        e for e in hub.events
        if e.get("toolCallId") == tool_call_id
        and e.get("type") in ("approval_request", "approval_resolved")
    ]


def _assert_strictly_increasing_versions(events):
    versions = [e.get("version") for e in events]
    assert all(isinstance(v, int) and v >= 1 for v in versions), versions
    assert versions == sorted(versions), versions
    assert len(set(versions)) == len(versions), versions  # 无重复=严格递增
    return versions


async def test_auto_decision_broadcasts_carry_monotonic_versions():
    store = ApprovalStateStore()
    await store.init()
    hub = _Hub()
    pipeline = ApprovalPipeline(
        hub, _Watcher(), _Cluster(), _Rules(), _AllowPolicy(), approval_store=store,
    )
    await pipeline.handle_message("host-A", "A", _request_msg("v-auto"))

    events = _lifecycle_events(hub, "v-auto")
    assert [e["type"] for e in events] == ["approval_request", "approval_resolved"]
    versions = _assert_strictly_increasing_versions(events)
    row = await store.get("host-A", "v-auto")
    assert versions[-1] == row["version"]  # 终态广播与权威状态行一致


async def test_legacy_ask_fails_closed_with_monotonic_versions():
    store = ApprovalStateStore()
    await store.init()
    hub = _Hub()
    pipeline = ApprovalPipeline(
        hub, _Watcher(), _Cluster(), _Rules(), _AskPolicy(), approval_store=store,
    )
    await pipeline.handle_message("host-A", "A", _request_msg("v-ask"))

    events = _lifecycle_events(hub, "v-ask")
    # ask 不再产生人工窗口,直接 fail-closed deny。
    assert [e["type"] for e in events] == ["approval_request", "approval_resolved"]
    assert events[-1]["decision"] == "deny"
    versions = _assert_strictly_increasing_versions(events)
    row = await store.get("host-A", "v-ask")
    assert versions[-1] == row["version"]


async def test_events_projection_exposes_version():
    from datetime import datetime, timezone

    store = ApprovalStateStore()
    await store.init()
    await store.transition(
        "host-p", "call-p", "received",
        request_event={
            "type": "approval_request",
            "timestamp": datetime.now(timezone.utc).isoformat(),
        },
    )
    row = await store.transition("host-p", "call-p", "evaluating")

    class _Audit:
        async def recent_tool_events(
            self, since, limit=2000, *, connection=None, before=None, until=None,
        ):
            assert connection is not None
            return []

        async def recent_model_events(
            self, since, limit=2000, *, connection=None, before=None, until=None,
        ):
            assert connection is not None
            return []

    had_audit = hasattr(server._state, "audit")
    had_store = hasattr(server._state, "approval_store")
    old_audit, old_store = (
        getattr(server._state, "audit", None),
        getattr(server._state, "approval_store", None),
    )
    server._state.audit = _Audit()
    server._state.approval_store = store
    try:
        resp = await server.runtime_events("1h")
    finally:
        if had_audit:
            server._state.audit = old_audit
        else:
            delattr(server._state, "audit")
        if had_store:
            server._state.approval_store = old_store
        else:
            delattr(server._state, "approval_store")

    events = resp["events"]
    projections = [e for e in events if e.get("type") == "approval_projection"]
    assert len(projections) == 1
    assert projections[0]["version"] == row["version"]


async def test_approval_history_exposes_structured_reviews():
    class _ApprovalStore:
        async def history(self, host_id, tool_call_id):
            assert (host_id, tool_call_id) == ("host-a", "call-a")
            return [{"state": "evaluating", "reason": "running"}]

    class _Audit:
        async def approval_reviews(self, host_id, tool_call_id):
            assert (host_id, tool_call_id) == ("host-a", "call-a")
            return [{
                "reviewer": "user-1", "stage": "first",
                "reason": "reviewed", "ts": "2026-08-03T00:00:00+00:00",
            }]

    names = ("approval_store", "audit")
    previous = {name: (hasattr(server._state, name), getattr(server._state, name, None))
                for name in names}
    server._state.approval_store = _ApprovalStore()
    server._state.audit = _Audit()
    try:
        response = await server.approval_state_history("host-a", "call-a")
    finally:
        for name, (had_value, value) in previous.items():
            if had_value:
                setattr(server._state, name, value)
            else:
                delattr(server._state, name)

    payload = response if isinstance(response, dict) else json.loads(response.body)
    assert payload["history"][0]["state"] == "evaluating"
    assert payload["reviews"][0]["reviewer"] == "user-1"
    assert payload["reviews"][0]["stage"] == "first"
