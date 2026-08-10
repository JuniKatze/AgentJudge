import asyncio
import uuid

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
