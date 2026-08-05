# backend/tests/test_cluster_single_attempt.py
import asyncio
import json
import pytest
from transport.cluster import ClusterManager, normalize_pointer_url, pointer_ssl_context
from transport.hub import ViewerHub


async def _noop_handler(host_id, host_name, raw):
    pass


def test_pointer_url_supports_legacy_and_tls_endpoints():
    assert normalize_pointer_url("agent.internal:8080") == "ws://agent.internal:8080/pointer"
    assert normalize_pointer_url("wss://agent.internal:443/pointer") == \
        "wss://agent.internal:443/pointer"
    assert pointer_ssl_context("ws://agent.internal:8080/pointer") is None
    assert pointer_ssl_context("wss://agent.internal:443/pointer") is not None


@pytest.mark.parametrize("address", [
    "http://agent.internal:8080", "wss://agent.internal", "ws://user@agent.internal:8080",
    "ws://agent.internal:8080/pointer?token=secret",
])
def test_pointer_url_rejects_unsafe_or_ambiguous_endpoints(address):
    with pytest.raises(ValueError):
        normalize_pointer_url(address)


async def test_single_attempt_returns_and_sets_failed():
    """connect_to_host must return (not loop) and set status to 'failed'
    when the address is unreachable (port 1 is always refused)."""
    hub = ViewerHub()
    cluster = ClusterManager(hub)
    cluster.set_message_handler(_noop_handler)

    host = {"id": "h", "name": "x", "address": "127.0.0.1:1", "token": ""}

    # wait_for guards against regression to infinite loop
    await asyncio.wait_for(
        cluster.connect_to_host(host),
        timeout=20,
    )

    assert cluster.host_status["h"] == "failed"


async def test_start_retries_failed_connection_until_stopped():
    hub = ViewerHub()
    cluster = ClusterManager(hub, reconnect_base_delay=0.01, reconnect_max_delay=0.02)
    attempts = 0

    async def fail_once_at_a_time(host):
        nonlocal attempts
        attempts += 1
        cluster.host_status[host["id"]] = "failed"

    cluster.connect_to_host = fail_once_at_a_time
    cluster.start({"id": "h", "name": "x", "address": "unused", "token": ""})
    try:
        for _ in range(30):
            if attempts >= 2:
                break
            await asyncio.sleep(0.01)
        assert attempts >= 2
    finally:
        cluster.stop("h")
        await asyncio.sleep(0)


class _RecordingHub:
    def __init__(self):
        self.events = []

    async def broadcast(self, payload):
        self.events.append(payload)


class _RecordingConnection:
    closed = False

    def __init__(self):
        self.messages = []

    async def send_str(self, payload):
        self.messages.append(payload)


class _AckingConnection(_RecordingConnection):
    def __init__(self, cluster, ack_after=1):
        super().__init__()
        self.cluster = cluster
        self.ack_after = ack_after

    async def send_str(self, payload):
        await super().send_str(payload)
        if len(self.messages) < self.ack_after:
            return
        sent = json.loads(payload)
        await self.cluster._handle_message_safely(
            "host-A", "A", json.dumps({
                "type": "approval_decision_ack",
                "decisionId": sent["decisionId"],
                "toolCallId": sent["toolCallId"],
                "applied": True,
            }),
        )


class _WindowAckingConnection(_RecordingConnection):
    def __init__(self, cluster):
        super().__init__()
        self.cluster = cluster

    async def send_str(self, payload):
        await super().send_str(payload)
        sent = json.loads(payload)
        await self.cluster._handle_message_safely(
            "host-A", "A", json.dumps({
                "type": "approval_window_ack",
                "extensionId": sent["extensionId"],
                "toolCallId": sent["toolCallId"],
                "applied": True,
                "timeoutMs": sent["timeoutMs"],
                "deadlineAt": "2026-07-28T13:00:00Z",
            }),
        )


async def test_handler_exception_immediately_fails_closed():
    async def broken_handler(*_args):
        raise RuntimeError("boom")

    hub = _RecordingHub()
    cluster = ClusterManager(hub)
    cluster.set_message_handler(broken_handler)
    conn = _RecordingConnection()
    cluster.host_connections["host-A"] = conn

    await cluster._handle_message_safely(
        "host-A", "A",
        '{"type":"approval_request","toolCallId":"broken-call"}',
    )

    assert '"decision": "deny"' in conn.messages[-1]
    assert hub.events[-1]["toolCallId"] == "broken-call"
    assert hub.events[-1]["decidedBy"] == "pipeline_error"


async def test_decision_waits_for_pointer_ack_and_reuses_id_on_retry():
    cluster = ClusterManager(_RecordingHub())
    cluster.set_message_handler(_noop_handler)
    conn = _AckingConnection(cluster, ack_after=2)
    cluster.host_connections["host-A"] = conn

    receipt = await cluster.send_decision_to_pointer(
        "host-A", "call-1", "allow", "approved",
        ack_timeout=0.1, attempts=2,
    )

    assert receipt["acknowledged"] is True
    assert receipt["applied"] is True
    assert len(conn.messages) == 2
    first, second = map(json.loads, conn.messages)
    assert first["decisionId"] == second["decisionId"] == receipt["decisionId"]
    assert first["toolCallId"] == "call-1"


async def test_disconnected_host_returns_unconfirmed_receipt():
    cluster = ClusterManager(_RecordingHub())
    receipt = await cluster.send_decision_to_pointer("missing", "call-1", "deny")
    assert receipt["acknowledged"] is False
    assert receipt["applied"] is False
    assert receipt["reason"] == "host_disconnected"


async def test_operator_window_waits_for_pointer_ack():
    cluster = ClusterManager(_RecordingHub())
    cluster.set_message_handler(_noop_handler)
    conn = _WindowAckingConnection(cluster)
    cluster.host_connections["host-A"] = conn

    receipt = await cluster.open_operator_window(
        "host-A", "call-1", timeout_seconds=60,
    )

    assert receipt["acknowledged"] is True
    assert receipt["applied"] is True
    assert receipt["timeoutMs"] == 60_000
    assert receipt["deadlineAt"] == "2026-07-28T13:00:00Z"
