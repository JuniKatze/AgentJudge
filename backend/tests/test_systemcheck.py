"""系统自检测试。"""

from systemcheck import run_self_check


class _ConfigStore:
    def __init__(self, watcher_cfg):
        self._watcher = watcher_cfg

    def watcher(self):
        return dict(self._watcher)


class _Registry:
    def __init__(self, hosts):
        self._hosts = hosts

    def all(self):
        return list(self._hosts)


class _Cluster:
    def __init__(self, statuses):
        self.host_status = dict(statuses)


class _ApprovalStore:
    def __init__(self, unconfirmed=()):
        self._unconfirmed = list(unconfirmed)

    async def list(self, state="", limit=2000):
        if state == "decided":
            return list(self._unconfirmed)
        return []


class _ReviewStore:
    def __init__(self, pending=()):
        self._pending = list(pending)

    async def list_pending(self, priority="", limit=2000):
        return list(self._pending)


class _Audit:
    def __init__(self, result):
        self._result = result

    async def verify_integrity(self):
        return dict(self._result)


async def test_self_check_reports_each_area():
    state = type("State", (), {
        "config_store": _ConfigStore({"enabled": True, "apiKey": "k", "model": "m1"}),
        "registry": _Registry([{"id": "h1", "enabled": True}]),
        "cluster": _Cluster({"h1": "connected"}),
        "approval_store": _ApprovalStore(),
        "review_store": _ReviewStore(),
        "audit": _Audit({"ok": True, "total": 3, "verified": 3}),
    })()
    result = await run_self_check(state)
    keys = {check["key"] for check in result["checks"]}
    assert keys == {
        "postgresql", "time_skew", "watcher", "pointer", "protocol_version",
        "review_backlog", "unconfirmed_decisions", "audit_integrity",
    }
    by_key = {check["key"]: check for check in result["checks"]}
    assert by_key["watcher"]["status"] == "ok"
    assert by_key["pointer"]["status"] == "ok"
    assert by_key["audit_integrity"]["status"] == "ok"
    assert result["summary"]["ok"] >= 5


async def test_self_check_flags_problems():
    state = type("State", (), {
        "config_store": _ConfigStore({"enabled": True, "apiKey": ""}),
        "registry": _Registry([{"id": "h1", "enabled": True}]),
        "cluster": _Cluster({"h1": "disconnected"}),
        "approval_store": _ApprovalStore(
            unconfirmed=[{"tool_call_id": "u1", "delivery_status": ""}],
        ),
        "review_store": _ReviewStore(
            pending=[{"tool_call_id": "p1", "created_at": "2026-01-01T00:00:00+00:00"}],
        ),
        "audit": _Audit({"ok": False, "total": 5, "verified": 2, "brokenAt": 3}),
    })()
    result = await run_self_check(state)
    by_key = {check["key"]: check for check in result["checks"]}
    assert by_key["watcher"]["status"] == "warn"          # 未配置 key
    assert by_key["pointer"]["status"] == "warn"          # 无在线主机
    assert by_key["review_backlog"]["status"] == "warn"  # 积压
    assert by_key["unconfirmed_decisions"]["status"] == "warn"
    assert by_key["audit_integrity"]["status"] == "fail"
    assert result["summary"]["fail"] == 1
