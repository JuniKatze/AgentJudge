import asyncio
from datetime import datetime, timezone

import pytest

from supervision.pipeline import ApprovalPipeline


pytestmark = pytest.mark.no_db


class _Hub:
    def __init__(self):
        self.events = []

    async def broadcast(self, payload):
        self.events.append(dict(payload))


class _Cluster:
    def __init__(self):
        self.sent = []

    async def send_to_host(self, host_id, payload):
        self.sent.append((host_id, dict(payload)))
        return True

    async def send_decision_to_pointer(
        self, host_id, tool_call_id, action, reason, *, decision_id,
    ):
        self.sent.append((host_id, {
            "type": "approval_decision", "toolCallId": tool_call_id,
            "decision": action, "reason": reason, "decisionId": decision_id,
        }))
        return {
            "acknowledged": True, "applied": True, "conflict": False,
            "decisionId": decision_id, "terminalDecision": action,
            "reason": "applied",
        }


class _ApprovalStore:
    async def open_for_host(self, host_id):
        return [{
            "tool_call_id": "call", "state": "received", "outcome": None,
            "context": {"session_id": "session"},
            "request_event": {"type": "approval_request", "toolCallId": "call"},
            "created_at": datetime.now(timezone.utc).isoformat(),
        }]


async def test_progress_renews_independently_and_user_cancel_stops_owner():
    hub = _Hub()
    cluster = _Cluster()
    pipeline = ApprovalPipeline(hub, object(), cluster, object(), object())
    ready = asyncio.Event()

    async def owner():
        await pipeline._start_approval_progress("host", "call", "lease")
        ready.set()
        await asyncio.Event().wait()

    task = asyncio.create_task(owner())
    await ready.wait()
    await pipeline._update_approval_progress("host", "call", {
        "phase": "watcher_reasoning", "model": "primary", "iteration": 3,
    })

    progress = [payload for _, payload in cluster.sent if payload["type"] == "approval_progress"]
    assert progress
    assert progress[-1]["leaseId"] == "lease"
    assert progress[-1]["sequence"] > progress[0]["sequence"]
    assert progress[-1]["model"] == "primary"
    assert progress[-1]["iteration"] == 3

    assert await pipeline.cancel_approval("host", "call") is True
    await asyncio.gather(task, return_exceptions=True)
    assert task.cancelled()
    assert any(
        payload["type"] == "approval_decision" and payload["decision"] == "deny"
        for _, payload in cluster.sent
    )
    resolved = next(event for event in hub.events if event["type"] == "approval_resolved")
    assert resolved["deliveryAcknowledged"] is True
    assert resolved["deliveryApplied"] is True


async def test_reconnect_snapshot_renews_the_same_active_approval():
    hub = _Hub()
    cluster = _Cluster()
    pipeline = ApprovalPipeline(
        hub, object(), cluster, object(), object(),
        approval_store=_ApprovalStore(),
    )
    ready = asyncio.Event()

    async def owner():
        await pipeline._start_approval_progress("host", "call", "lease-old")
        ready.set()
        await asyncio.Event().wait()

    task = asyncio.create_task(owner())
    await ready.wait()
    try:
        await pipeline.reconcile_pointer_state("host", {
            "pending": [{
                "toolCallId": "call", "leaseId": "lease-new",
                "leaseSequence": 20,
            }],
            "terminal": [],
        })

        assert not task.done()
        state = pipeline._progress_state[("host", "call")]
        assert state["leaseId"] == "lease-new"
        assert state["sequence"] > 20
        renewed = [
            payload for _, payload in cluster.sent
            if payload.get("type") == "approval_progress"
        ][-1]
        assert renewed["leaseId"] == "lease-new"
        assert renewed["sequence"] > 20
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
