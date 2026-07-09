# dashboard/tests/test_cluster_single_attempt.py
import asyncio
import pytest
from agentjudge.transport.cluster import ClusterManager
from agentjudge.transport.hub import ViewerHub


async def _noop_handler(host_id, host_name, raw):
    pass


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
