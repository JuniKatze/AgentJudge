import asyncio
import uuid

from audit.store import AuditStore
from runtime.leadership import RuntimeLeadership
from store.pg import RuntimeLease


class FakeCluster:
    def __init__(self):
        self.started = []
        self.stop_count = 0

    def start(self, host):
        self.started.append(host["id"])

    async def stop_all(self):
        self.stop_count += 1


class FakeLease:
    def __init__(self, *, acquired=True, healthy=True):
        self.acquired = acquired
        self.is_healthy = healthy
        self.released = False

    async def acquire(self):
        return self.acquired

    async def healthy(self):
        return self.is_healthy

    async def release(self):
        self.released = True


async def test_uncontended_instance_becomes_active_and_starts_hosts():
    cluster = FakeCluster()
    lease = FakeLease()

    async def activate():
        return [{"id": "pointer-a"}, {"id": "pointer-b"}]

    leadership = RuntimeLeadership(
        cluster, activate, lease_factory=lambda: lease, takeover_grace=0,
    )
    await leadership.reconcile_once()

    assert leadership.active
    assert leadership.status()["supervisionActive"] is True
    assert cluster.started == ["pointer-a", "pointer-b"]

    await leadership.stop()
    assert lease.released is True
    assert cluster.stop_count == 1


async def test_contender_stays_standby_without_opening_pointer_connections():
    cluster = FakeCluster()
    lease = FakeLease(acquired=False)

    async def activate():
        raise AssertionError("standby must not activate")

    leadership = RuntimeLeadership(cluster, activate, lease_factory=lambda: lease)
    await leadership.reconcile_once()

    assert leadership.role == "standby"
    assert cluster.started == []
    assert "another instance" in leadership.last_error


async def test_standby_takes_over_after_previous_owner_releases():
    cluster = FakeCluster()
    leases = [FakeLease(acquired=False), FakeLease(acquired=True)]

    async def activate():
        return [{"id": "pointer-a"}]

    leadership = RuntimeLeadership(
        cluster, activate, lease_factory=lambda: leases.pop(0), takeover_grace=0,
    )
    await leadership.reconcile_once()
    assert leadership.role == "standby"

    await leadership.reconcile_once()
    assert leadership.role == "active"
    assert cluster.started == ["pointer-a"]


async def test_lost_lease_fences_transport_before_re_election():
    cluster = FakeCluster()
    active_lease = FakeLease()
    next_lease = FakeLease(acquired=False)
    leases = [active_lease, next_lease]

    async def activate():
        return [{"id": "pointer-a"}]

    leadership = RuntimeLeadership(
        cluster, activate, lease_factory=lambda: leases.pop(0), takeover_grace=0,
    )
    await leadership.reconcile_once()
    active_lease.is_healthy = False
    await leadership.reconcile_once()

    assert leadership.role == "standby"
    assert cluster.stop_count == 1
    assert active_lease.released is True
    assert cluster.started == ["pointer-a"]


async def test_transport_stops_before_standby_role_is_published():
    lease = FakeLease()
    observed = []

    class OrderingCluster(FakeCluster):
        async def stop_all(self):
            observed.append((leadership.role, leadership.active))
            await super().stop_all()

    cluster = OrderingCluster()

    async def activate():
        return [{"id": "pointer-a"}]

    leadership = RuntimeLeadership(
        cluster, activate, lease_factory=lambda: lease, takeover_grace=0,
    )
    await leadership.reconcile_once()
    lease.is_healthy = False
    await leadership.reconcile_once()

    assert observed == [("active", False)]
    assert leadership.role == "standby"


async def test_background_monitor_is_cancellable():
    cluster = FakeCluster()
    lease = FakeLease()

    async def activate():
        return []

    leadership = RuntimeLeadership(
        cluster, activate, lease_factory=lambda: lease, poll_interval=0.01,
    )
    await leadership.start()
    await asyncio.sleep(0)
    await leadership.stop()

    assert leadership.role == "standby"


async def test_two_database_backed_replicas_have_one_active_and_take_over():
    """Exercise the same PostgreSQL fence used by deployed replicas."""
    lease_name = f"agentjudge:test-takeover:{uuid.uuid4()}"
    first_cluster = FakeCluster()
    second_cluster = FakeCluster()

    async def activate():
        return [{"id": "pointer-a"}]

    first = RuntimeLeadership(
        first_cluster, activate,
        lease_factory=lambda: RuntimeLease(lease_name), takeover_grace=0,
    )
    second = RuntimeLeadership(
        second_cluster, activate,
        lease_factory=lambda: RuntimeLease(lease_name), takeover_grace=0,
    )
    await first.reconcile_once()
    await second.reconcile_once()
    assert first.active is True
    assert second.active is False
    assert first_cluster.started == ["pointer-a"]
    assert second_cluster.started == []

    await first.stop()
    await second.reconcile_once()
    assert second.active is True
    assert second_cluster.started == ["pointer-a"]
    await second.stop()


async def test_database_session_loss_fences_then_allows_standby_takeover():
    lease_name = f"agentjudge:test-session-loss:{uuid.uuid4()}"
    first_cluster = FakeCluster()
    second_cluster = FakeCluster()

    async def activate():
        return [{"id": "pointer-a"}]

    first = RuntimeLeadership(
        first_cluster, activate,
        lease_factory=lambda: RuntimeLease(lease_name), takeover_grace=0,
    )
    second = RuntimeLeadership(
        second_cluster, activate,
        lease_factory=lambda: RuntimeLease(lease_name), takeover_grace=0,
    )
    await first.reconcile_once()
    await second.reconcile_once()
    assert first.active and not second.active

    await first._lease._conn.close()
    await first.reconcile_once()
    assert first.role == "standby"
    assert first_cluster.stop_count == 1
    await second.reconcile_once()
    assert second.active
    assert second_cluster.started == ["pointer-a"]

    await first.stop()
    await second.stop()


async def test_standby_reverifies_shared_anchor_before_takeover():
    """A standby sees the active replica's anchor writes before activation."""
    lease_name = f"agentjudge:test-anchor-takeover:{uuid.uuid4()}"
    first_audit, second_audit = AuditStore(), AuditStore()
    await first_audit.init()
    await second_audit.init()
    first_cluster, second_cluster = FakeCluster(), FakeCluster()
    second_activation_checks = []

    async def activate_first():
        assert (await first_audit.verify_integrity())["ok"] is True
        return [{"id": "pointer-a"}]

    async def activate_second():
        checked = await second_audit.verify_integrity()
        second_activation_checks.append(checked)
        if not checked["ok"]:
            raise RuntimeError(checked.get("reason") or "integrity failed")
        return [{"id": "pointer-a"}]

    first = RuntimeLeadership(
        first_cluster, activate_first,
        lease_factory=lambda: RuntimeLease(lease_name), takeover_grace=0,
    )
    second = RuntimeLeadership(
        second_cluster, activate_second,
        lease_factory=lambda: RuntimeLease(lease_name), takeover_grace=0,
    )
    await first.reconcile_once()
    await second.reconcile_once()
    assert first.active and not second.active

    await first_audit.record({
        "session_id": "shared-anchor-session", "host_id": "h",
        "tool_call_id": "shared-anchor-call", "ts": "2026-08-11T00:00:00Z",
        "tool_name": "bash", "args": "ls", "final_action": "allow",
        "decided_by": "watcher",
    })
    await first.stop()
    await second.reconcile_once()

    assert second.active is True
    assert second_activation_checks[-1]["ok"] is True
    assert second_activation_checks[-1]["verified"] == 1
    await second.stop()
