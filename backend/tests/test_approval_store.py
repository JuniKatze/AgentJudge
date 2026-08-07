from datetime import datetime, timedelta, timezone

from supervision.approval_store import ApprovalStateStore, serializable_context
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


class _Unused:
    pass


class _ConflictCluster:
    """Pointer ACK 报告不同终态(conflict):applied=false, conflict=true。"""

    async def send_decision_to_pointer(
        self, host_id, tool_call_id, decision, reason="", decision_id="",
    ):
        return {
            "acknowledged": True, "applied": False, "conflict": True,
            "decisionId": decision_id,
            "terminalDecision": "deny",
            "reason": "Tool call already has a different terminal decision",
        }


async def test_approval_state_is_durable_and_keeps_transition_history():
    store = ApprovalStateStore()
    await store.init()
    deadline = datetime.now(timezone.utc) + timedelta(seconds=60)

    await store.transition(
        "host-a", "call-a", "received",
        context={"session_id": "s1", "_t0": 42.0, "_dlp_config": {"enabled": True}},
        request_event={"type": "approval_request", "toolCallId": "call-a"},
    )
    await store.transition("host-a", "call-a", "evaluating")
    await store.transition(
        "host-a", "call-a", "pending_operator",
        analysis_event={"type": "approval_analysis", "toolCallId": "call-a"},
        deadline_at=deadline,
    )

    open_rows = await store.open_for_host("host-a")
    assert len(open_rows) == 1
    assert open_rows[0]["state"] == "pending_operator"
    assert open_rows[0]["context"]["session_id"] == "s1"
    assert open_rows[0]["context"]["dlp_config"] == {"enabled": True}
    assert "_t0" not in open_rows[0]["context"]

    await store.transition(
        "host-a", "call-a", "decision_sent", outcome="deny",
        decision_id="decision-a", actor="admin",
    )
    await store.transition(
        "host-a", "call-a", "pointer_ack", outcome="deny",
        decision_id="decision-a", delivery_status="applied",
    )
    closed = await store.transition(
        "host-a", "call-a", "closed", outcome="deny",
        decision_id="decision-a", delivery_status="applied",
    )
    assert closed["state"] == "closed"
    assert await store.open_for_host("host-a") == []
    history = await store.history("host-a", "call-a")
    assert [row["to_state"] for row in history] == [
        "received", "evaluating", "pending_operator",
        "decision_sent", "pointer_ack", "closed",
    ]


async def test_terminal_approval_cannot_be_reopened_by_late_message():
    store = ApprovalStateStore()
    await store.init()
    await store.transition("host-a", "call-b", "received")
    await store.transition("host-a", "call-b", "closed", outcome="deny")
    row = await store.transition("host-a", "call-b", "pending_operator")
    assert row["state"] == "closed"


async def test_terminal_cannot_be_overwritten_by_another_terminal():
    """closed→closed / closed→failed 的迟到消息不得覆盖终态。"""
    store = ApprovalStateStore()
    await store.init()
    await store.transition("host-a", "call-t", "received")
    await store.transition("host-a", "call-t", "closed", outcome="deny", reason="first")
    again = await store.transition("host-a", "call-t", "closed", outcome="allow", reason="late")
    assert again["state"] == "closed" and again["outcome"] == "deny"
    failed = await store.transition("host-a", "call-t", "failed", reason="late")
    assert failed["state"] == "closed"


async def test_reserve_rejects_call_id_collision_across_hosts():
    store = ApprovalStateStore()
    await store.init()
    first = await store.reserve(
        "host-a", "globally-unique-call",
        context={"session_id": "s1"},
        request_event={"toolCallId": "globally-unique-call"},
    )
    duplicate = await store.reserve(
        "host-b", "globally-unique-call",
        context={"session_id": "s2"},
        request_event={"toolCallId": "globally-unique-call"},
    )
    assert first is not None and first["host_id"] == "host-a"
    assert duplicate is None
    assert await store.get("host-b", "globally-unique-call") is None


def test_serializable_context_removes_process_local_values():
    value = serializable_context({
        "session_id": "s", "_t0": 1.0, "_deadline_mono": 2.0,
        "_dlp_config": {"enabled": False},
    })
    assert value == {"session_id": "s", "dlp_config": {"enabled": False}}


async def test_pipeline_recovers_pending_operator_from_pointer_snapshot():
    store = ApprovalStateStore()
    await store.init()
    deadline = datetime.now(timezone.utc) + timedelta(seconds=60)
    context = {
        "host_id": "host-r", "host_name": "recovery-host",
        "tool_call_id": "call-r", "session_id": "session-r",
        "tool_name": "exec", "args": "echo ok", "ts": datetime.now(timezone.utc).isoformat(),
    }
    request = {
        "type": "approval_request", "hostId": "host-r",
        "toolCallId": "call-r", "toolName": "exec",
    }
    analysis = {
        "type": "approval_analysis", "hostId": "host-r",
        "toolCallId": "call-r", "llm_analysis": {"decision": "ask"},
    }
    await store.transition("host-r", "call-r", "received", context=context, request_event=request)
    await store.transition(
        "host-r", "call-r", "pending_operator", context=context,
        analysis_event=analysis, deadline_at=deadline,
    )

    hub = _Hub()
    pipeline = ApprovalPipeline(
        hub, _Unused(), _Cluster(), _Unused(), _Unused(), approval_store=store,
    )
    await pipeline.reconcile_pointer_state("host-r", {
        "pending": [{"toolCallId": "call-r", "deadlineAt": deadline.isoformat()}],
        "terminal": [],
    })
    assert await pipeline.has_pending() is True
    assert [event["type"] for event in hub.events] == [
        "approval_request", "approval_analysis",
    ]

    assert await pipeline.resolve_operator_decision("call-r", "deny", "admin") is True
    row = await store.get("host-r", "call-r")
    assert row["state"] == "closed"
    assert row["delivery_status"] == "applied"


async def test_deliver_decision_reports_conflict_ack():
    """D2③: Pointer ACK 报告不同终态(conflict)时必须记为冲突,
    终态迁移到 closed 且 delivery_status='conflict',而不是伪装成已应用。"""
    store = ApprovalStateStore()
    await store.init()
    pipeline = ApprovalPipeline(
        _Hub(), _Unused(), _ConflictCluster(), _Unused(), _Unused(),
        approval_store=store,
    )
    receipt = await pipeline._deliver_decision(
        "host-c", "call-conflict", "allow", "approved", decision_id="d-conflict",
    )
    assert receipt["acknowledged"] is True
    assert receipt["conflict"] is True
    row = await store.get("host-c", "call-conflict")
    assert row["state"] == "closed"
    assert row["delivery_status"] == "conflict"
    # 终态 outcome 采用 Pointer 报回的 terminalDecision(deny),不伪装成 allow 已应用。
    assert row["outcome"] == "deny"


async def test_reconcile_does_not_overwrite_backend_authoritative_decision():
    """Backend 已有权威裁决(decision_sent)时,Pointer 单方 terminal 快照
    不得覆盖 Backend 的 outcome;不一致必须记 conflict。"""
    store = ApprovalStateStore()
    await store.init()
    context = {
        "host_id": "host-m8", "host_name": "m8-host",
        "tool_call_id": "call-m8", "session_id": "session-m8",
        "tool_name": "exec", "args": "echo ok", "ts": datetime.now(timezone.utc).isoformat(),
    }
    await store.transition(
        "host-m8", "call-m8", "received", context=context,
        request_event={"type": "approval_request", "toolCallId": "call-m8"},
    )
    # Backend 已发出权威 deny。
    await store.transition(
        "host-m8", "call-m8", "decision_sent", outcome="deny",
        decision_id="backend-deny", reason="确定性规则命中",
    )

    pipeline = ApprovalPipeline(
        _Hub(), _Unused(), _Cluster(), _Unused(), _Unused(), approval_store=store,
    )
    # Pointer 快照却声称 allow —— 不得覆盖 Backend 的 deny。
    await pipeline.reconcile_pointer_state("host-m8", {
        "pending": [],
        "terminal": [{
            "toolCallId": "call-m8", "decision": "allow",
            "decisionId": "pointer-allow", "reason": "x",
        }],
    })
    row = await store.get("host-m8", "call-m8")
    assert row["state"] == "closed"
    assert row["outcome"] == "deny", "Backend 权威 deny 不能被 Pointer allow 覆盖"
    assert row["delivery_status"] == "conflict"
    assert row["decision_id"] == "backend-deny"
