"""PointerHealthMonitor 周期告警状态机测试。"""

import time

import pytest

from runtime.health_alerts import PointerHealthMonitor

pytestmark = pytest.mark.no_db


class _Registry:
    def __init__(self, hosts):
        self._hosts = hosts

    def all(self):
        return self._hosts


class _Cluster:
    def __init__(self, connected):
        self._connected = set(connected)

    def set_connected(self, ids):
        self._connected = set(ids)

    @property
    def host_status(self):
        return {host_id: ("connected" if host_id in self._connected else "disconnected")
                for host_id in ("h1", "h2")}


class _Audit:
    def __init__(self):
        self.alerts = []

    async def note_alert(self, session_id="", host_id="", host_name="",
                         source="", kind="", detail="", ts=""):
        self.alerts.append((kind, detail))


class _Send:
    def __init__(self):
        self.sent = []

    async def __call__(self, cfg, message):
        self.sent.append(message)
        return {"email": False, "feishu": True, "errors": []}


def _make(connected=("h1",), *, interval=1, alert_after=1, realert_every=3,
          notify_enabled=True, send=None):
    registry = _Registry([
        {"id": "h1", "enabled": True, "name": "A"},
        {"id": "h2", "enabled": True, "name": "B"},
    ])
    cluster = _Cluster(connected)
    audit = _Audit()
    sender = send or _Send()
    monitor = PointerHealthMonitor(
        registry=registry, cluster=cluster,
        notify_config=lambda: {"enabled": notify_enabled, "feishu": {"enabled": True}},
        audit=audit, send=sender,
    )
    monitor._interval_s = interval
    monitor._alert_after_s = alert_after
    monitor._realert_every_s = realert_every
    return monitor, cluster, audit, sender


async def test_all_offline_sends_one_alert_after_grace_and_recovers():
    monitor, cluster, audit, sender = _make(connected=())
    # 连续离线但未到告警阈值：不告警。
    await monitor._check_once()
    assert sender.sent == []
    assert audit.alerts == []
    # 模拟时间流逝超过 alert_after：首次告警。
    monitor._offline_since = time.monotonic() - monitor._alert_after_s - 1
    await monitor._check_once()
    assert len(sender.sent) == 1
    assert "全部离线" in sender.sent[0]["subject"]
    assert audit.alerts[-1][0] == "pointer_offline"
    # 持续离线、未到复报间隔：不重复告警。
    await monitor._check_once()
    assert len(sender.sent) == 1
    # 恢复：发恢复通知并重置状态。
    cluster.set_connected(("h1",))
    await monitor._check_once()
    assert len(sender.sent) == 2
    assert "已恢复" in sender.sent[1]["subject"]
    assert audit.alerts[-1][0] == "pointer_recovered"
    # 恢复后再离线：重新走完整状态机。
    cluster.set_connected(())
    await monitor._check_once()
    assert len(sender.sent) == 2  # 未过阈值
    monitor._offline_since = time.monotonic() - monitor._alert_after_s - 1
    await monitor._check_once()
    assert len(sender.sent) == 3


async def test_sustained_offline_realerts_after_interval():
    monitor, cluster, audit, sender = _make(connected=())
    monitor._offline_since = time.monotonic() - monitor._alert_after_s - 1
    await monitor._check_once()
    assert len(sender.sent) == 1
    # 模拟持续离线超过复报间隔：再次告警。
    monitor._last_alert_at = time.monotonic() - monitor._realert_every_s - 1
    await monitor._check_once()
    assert len(sender.sent) == 2
    assert all("全部离线" in m["subject"] for m in sender.sent)


async def test_no_registered_hosts_is_not_an_outage():
    monitor, cluster, audit, sender = _make(connected=())
    monitor._registry = _Registry([])
    await monitor._check_once()
    assert sender.sent == []
    assert audit.alerts == []


async def test_notify_disabled_skips_delivery_but_still_records_alert():
    monitor, cluster, audit, sender = _make(connected=(), notify_enabled=False)
    monitor._offline_since = time.monotonic() - monitor._alert_after_s - 1
    await monitor._check_once()
    assert sender.sent == []          # 通道禁用不发送
    assert audit.alerts[-1][0] == "pointer_offline"  # 但告警事实仍落库


async def test_partial_connectivity_is_healthy():
    monitor, cluster, audit, sender = _make(connected=("h1",))
    await monitor._check_once()
    assert sender.sent == []
    assert audit.alerts == []
