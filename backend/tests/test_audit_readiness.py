import hashlib
import hmac

import pytest

import audit.store as store_module
from audit import anchor
from audit.store import AuditStore


pytestmark = pytest.mark.no_db


class _Acquire:
    def __init__(self, connection):
        self.connection = connection

    async def __aenter__(self):
        return self.connection

    async def __aexit__(self, *_args):
        return False


class _Pool:
    def __init__(self, connection):
        self.connection = connection

    def acquire(self):
        return _Acquire(self.connection)


class _Connection:
    def __init__(self, tip, *, lock_available=True):
        self.tip = tip
        self.lock_available = lock_available
        self.queries = []

    async def fetchval(self, query, *_args):
        self.queries.append(query)
        if "pg_try_advisory_lock" in query:
            return self.lock_available
        if "COUNT(*) FROM audit_tips" in query:
            return 0
        if "SELECT EXISTS" in query:
            return False
        raise AssertionError(f"unexpected readiness query: {query}")

    async def fetchrow(self, query, *_args):
        self.queries.append(query)
        return self.tip

    async def execute(self, query, *_args):
        self.queries.append(query)
        return "SELECT 1"


async def test_readiness_with_100k_cached_rows_never_scans_history(tmp_path, monkeypatch):
    """100k-row history stays O(1) with respect to tool-call rows."""
    key = b"readiness-test-key"
    event = {
        "v": 1,
        "type": "tip",
        "ts": "2026-08-11T00:00:00+00:00",
        "session_id": "session-latest",
        "count": 100_000,
        "tip": "a" * 64,
    }
    path = tmp_path / "audit-anchor.jsonl"
    path.touch()
    anchor.append(path, key, event)
    tip_mac = hmac.new(
        key, f"{event['count']}|{event['tip']}".encode(), hashlib.sha256,
    ).hexdigest()
    connection = _Connection({
        "count": event["count"], "tip": event["tip"], "mac": tip_mac,
    })

    store = AuditStore()
    store._hmac_key = key
    store._anchor_file = path
    store._expected_latest_anchor = store._anchor_signature(event)
    store._last_full_integrity = {
        "ok": True, "total": 100_000, "verified": 100_000,
        "brokenAt": None, "reason": None, "checkMode": "full",
        "lastFullVerifiedAt": "2026-08-11T00:00:00+00:00",
    }
    async def fake_pool():
        return _Pool(connection)
    monkeypatch.setattr(store_module, "get_pool", fake_pool)

    result = await store.verify_readiness()
    assert result["ok"] is True
    assert result["checkMode"] == "lightweight"
    assert result["total"] == 100_000
    assert not any("tool_calls" in query for query in connection.queries)


async def test_readiness_uses_cache_while_anchor_commit_is_in_progress(
    tmp_path, monkeypatch,
):
    connection = _Connection(None, lock_available=False)
    store = AuditStore()
    store._last_full_integrity = {
        "ok": True, "total": 100_000, "verified": 100_000,
        "brokenAt": None, "reason": None, "checkMode": "full",
        "lastFullVerifiedAt": "2026-08-11T00:00:00+00:00",
    }
    async def fake_pool():
        return _Pool(connection)
    monkeypatch.setattr(store_module, "get_pool", fake_pool)
    monkeypatch.setattr(
        store_module.external_anchor, "read_latest",
        lambda *_args: (_ for _ in ()).throw(AssertionError("must not read mid-commit")),
    )

    result = await store.verify_readiness()
    assert result["ok"] is True
    assert result["checkMode"] == "cached-during-audit-write"


def test_latest_anchor_tail_rejects_incomplete_write(tmp_path):
    key = b"tail-key"
    path = tmp_path / "anchor.jsonl"
    path.touch()
    anchor.append(path, key, {
        "v": 1, "type": "tip", "session_id": "s", "count": 1, "tip": "x",
    })
    with path.open("ab") as handle:
        handle.write(b'{"v":1')
    latest, error = anchor.read_latest(path, key)
    assert latest is None
    assert "incomplete" in error
