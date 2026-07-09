import asyncio

from agentjudge.transport.hub import ViewerHub


class _FakeWS:
    """Minimal viewer socket double — records what was sent to it."""
    closed = False

    def __init__(self):
        self.sent: list[str] = []

    async def send_str(self, text: str) -> None:
        self.sent.append(text)


def test_buffers_replayable_events_but_not_host_status():
    hub = ViewerHub()

    async def go():
        await hub.broadcast({"type": "approval_request", "toolCallId": "tc-1"})
        await hub.broadcast({"type": "host_status", "hostId": "h1", "status": "connected"})
        await hub.broadcast({"type": "approval_resolved", "toolCallId": "tc-1", "decision": "allow"})

    asyncio.run(go())
    snap = hub.snapshot()
    types = [e["type"] for e in snap]
    assert types == ["approval_request", "approval_resolved"]   # host_status excluded


def test_late_viewer_can_replay_history():
    hub = ViewerHub()
    late = _FakeWS()

    async def go():
        # Events happened before the viewer connected.
        await hub.broadcast({"type": "approval_request", "toolCallId": "tc-1"})
        await hub.broadcast({"type": "approval_analysis", "toolCallId": "tc-1"})
        # Viewer connects now and gets the snapshot replayed to it.
        hub.add(late)
        snap = hub.snapshot()
        assert snap, "snapshot should not be empty"

    asyncio.run(go())
    assert len(hub.snapshot()) == 2


def test_buffer_is_bounded():
    hub = ViewerHub(history=3)

    async def go():
        for i in range(10):
            await hub.broadcast({"type": "approval_request", "toolCallId": f"tc-{i}"})

    asyncio.run(go())
    snap = hub.snapshot()
    assert len(snap) == 3
    assert [e["toolCallId"] for e in snap] == ["tc-7", "tc-8", "tc-9"]   # newest kept
