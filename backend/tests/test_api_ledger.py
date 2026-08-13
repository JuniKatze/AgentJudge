"""Unified event-ledger read model tests."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from api.ledger import _encode_cursor, load_ledger


class _Audit:
    async def recent_tool_events(
        self, _since, limit=2000, *, connection=None, before=None, until=None,
    ):
        assert connection is not None
        return [{
            "kind": "tool", "toolCallId": "same", "hostId": "h1",
            "timestamp": "2026-08-09T06:00:00+00:00", "createdAt": 10,
            "status": "resolved", "decision": "deny",
        }]

    async def recent_model_events(
        self, _since, limit=2000, *, connection=None, before=None, until=None,
    ):
        assert connection is not None
        return [{
            "kind": "api", "runId": "run-1", "hostId": "h1",
            "timestamp": "2026-08-09T05:00:00+00:00", "createdAt": 8,
        }]


class _Approvals:
    async def list_open(
        self, _since, *, until=None, before=None, limit=500, connection=None,
    ):
        assert connection is not None
        now = datetime.now(timezone.utc).isoformat()
        return [
            {
                "tool_call_id": "same", "host_id": "h1", "state": "evaluating",
                "version": 2, "ledger_id": 12, "created_at": now,
                "request_event": {"timestamp": now},
            },
            {
                "tool_call_id": "pending", "host_id": "h1", "state": "evaluating",
                "version": 1, "ledger_id": 11, "created_at": now,
                "request_event": {"timestamp": now},
            },
        ]


class _Reviews:
    async def for_tool_calls(self, tool_call_ids, *, connection=None):
        assert connection is not None
        return [item for item in [
            {"tool_call_id": "same", "state": "resolved"},
            {"tool_call_id": "orphan", "state": "pending"},
        ] if item["tool_call_id"] in tool_call_ids]


async def test_ledger_reconciles_duplicate_facts_and_scopes_reviews():
    result = await load_ledger(SimpleNamespace(
        audit=_Audit(), approval_store=_Approvals(), review_store=_Reviews(),
    ), "7d")
    tools = {event["toolCallId"]: event for event in result["events"] if event["kind"] == "tool"}
    assert set(tools) == {"same", "pending"}
    assert tools["same"]["status"] == "resolved"
    assert tools["same"]["decision"] == "deny"
    assert result["reviews"] == [{"tool_call_id": "same", "state": "resolved"}]
    assert result["truncated"] is False
    # Projection stores are faked here; the exact total deliberately comes
    # from the transactional database count rather than inferred page length.
    assert result["available"] == 0
    assert result["next_cursor"] is None


async def test_ledger_returns_an_opaque_cursor_instead_of_silent_truncation():
    state = SimpleNamespace(
        audit=_Audit(), approval_store=_Approvals(), review_store=_Reviews(),
    )
    first = await load_ledger(state, "7d", limit=1)
    assert first["count"] == 1
    assert first["truncated"] is True
    assert first["next_cursor"]
    second = await load_ledger(
        state, "7d", limit=1, cursor=first["next_cursor"],
    )
    assert second["events"]
    assert second["events"][0] != first["events"][0]


async def test_ledger_rejects_unknown_range():
    with pytest.raises(ValueError, match="range_key"):
        await load_ledger(SimpleNamespace(), "30d")


async def test_ledger_rejects_invalid_cursor_before_querying_storage():
    with pytest.raises(ValueError, match="cursor"):
        await load_ledger(SimpleNamespace(), "1h", cursor="not-a-cursor")


def _stale_cursor(hours_old: float, range_key: str = "1h") -> str:
    """构造一个 `hours_old` 小时前生成、窗口跨度与 range_key 匹配的 keyset 游标。"""
    now = datetime.now(timezone.utc)
    stale_until = now - timedelta(hours=hours_old)
    since = stale_until - timedelta(hours=1)
    event = {"timestamp": stale_until.isoformat(), "_sourceRank": 3, "createdAt": 10}
    return _encode_cursor(event, since, stale_until, range_key)


async def test_ledger_accepts_stale_cursor_within_grace_period():
    """页面停留/切走标签页后回来翻页是正常用法:宽限期内的旧游标必须可用。"""
    state = SimpleNamespace(
        audit=_Audit(), approval_store=_Approvals(), review_store=_Reviews(),
    )
    result = await load_ledger(
        state, "1h", limit=1, cursor=_stale_cursor(hours_old=2),
    )
    assert result["events"]


async def test_ledger_rejects_cursor_beyond_grace_period():
    state = SimpleNamespace(
        audit=_Audit(), approval_store=_Approvals(), review_store=_Reviews(),
    )
    with pytest.raises(ValueError, match="cursor is expired"):
        await load_ledger(state, "1h", cursor=_stale_cursor(hours_old=5))
