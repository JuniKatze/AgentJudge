"""Unified event-ledger read model tests."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from api.ledger import load_ledger
from audit.store import AuditStore
from store.pg import get_pool
from supervision.approval_store import ApprovalStateStore
from supervision.review_store import ReviewStore


class _Audit:
    async def recent_tool_events(
        self, _since, limit=2000, *, connection=None, before=None, until=None,
    ):
        assert connection is not None
        return [{
            "kind": "tool", "toolCallId": "same", "hostId": "h1",
            "hostName": "生产主机",
            "timestamp": "2026-08-09T06:00:00+00:00", "createdAt": 10,
            "status": "resolved", "decision": "deny",
            "decidedBy": "watcher",
            "analysis": {"decision": "deny", "severity": "high"},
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


def _state() -> SimpleNamespace:
    return SimpleNamespace(
        audit=_Audit(), approval_store=_Approvals(), review_store=_Reviews(),
    )


async def test_ledger_reconciles_duplicate_facts_and_scopes_reviews():
    result = await load_ledger(_state(), "all", limit=20)
    tools = {event["toolCallId"]: event for event in result["events"] if event["kind"] == "tool"}
    assert set(tools) == {"same", "pending"}
    assert tools["same"]["status"] == "resolved"
    assert tools["same"]["decision"] == "deny"
    assert result["reviews"] == [{"tool_call_id": "same", "state": "resolved"}]
    # 全部视图 = 3 条调和事件；待复核/已复核按 review_items 状态计数。
    assert result["total"] == 3
    assert result["totals"] == {"all": 3, "pending": 0, "resolved": 1}
    # Projection stores are faked here; the exact total deliberately comes
    # from the transactional database count rather than inferred page length.
    assert result["available"] == 0
    assert result["summary"] == {
        "pending_reviews": 0,
        "resolved_reviews": 0,
        "blocked_events": 0,
        "model_observations": 0,
    }
    # 筛选项来自窗口内全部事件，而不是当前页。
    assert result["facets"]["hosts"] == ["h1", "生产主机"]
    assert set(result["facets"]["sources"]) == {"Watcher", "默认策略", "模型观察"}


async def test_ledger_summary_covers_the_whole_time_window():
    """Summary cards must not depend on the current page."""
    pool = await get_pool()
    async with pool.acquire() as connection:
        await connection.execute(
            "INSERT INTO tool_calls "
            "(session_id,session_seq,host_id,tool_call_id,ts,ts_at,tool_name,args,final_action) "
            "VALUES "
            "('summary-1',1,'h1','summary-pending',NOW()::text,NOW(),'exec','{}','allow'), "
            "('summary-2',1,'h1','summary-resolved',NOW()::text,NOW(),'exec','{}','deny'), "
            "('summary-3',1,'h1','summary-blocked',NOW()::text,NOW(),'exec','{}','deny'), "
            "('summary-old',1,'h1','summary-outside',NOW()::text,NOW()-INTERVAL '2 hours','exec','{}','deny')"
        )
        await connection.execute(
            "INSERT INTO model_runs (session_id,host_id,run_id,ts,ts_at,phase,provider,model) "
            "VALUES ('summary-model','h1','summary-run',NOW()::text,NOW(),'start','test','model')"
        )
        await connection.execute(
            "INSERT INTO review_items (tool_call_id,host_id,state) VALUES "
            "('summary-pending','h1','pending'), "
            "('summary-resolved','h1','resolved'), "
            "('summary-outside','h1','pending')"
        )

    result = await load_ledger(SimpleNamespace(
        audit=AuditStore(), approval_store=ApprovalStateStore(), review_store=ReviewStore(),
    ), "1h", limit=1)

    assert result["available"] == 4
    assert result["summary"] == {
        "pending_reviews": 1,
        "resolved_reviews": 1,
        "blocked_events": 2,
        "model_observations": 1,
    }
    assert result["total"] == 4


async def test_ledger_offset_pagination_returns_disjoint_pages():
    state = _state()
    first = await load_ledger(state, "all", limit=1, offset=0)
    assert first["count"] == 1
    assert first["total"] == 3
    second = await load_ledger(state, "all", limit=1, offset=1)
    assert second["events"]
    assert second["events"][0] != first["events"][0]
    assert first["events"][0]["createdAt"] >= second["events"][0]["createdAt"]


async def test_ledger_view_filter_counts_and_slices():
    state = _state()
    pending = await load_ledger(state, "all", view="pending", limit=20)
    resolved = await load_ledger(state, "all", view="resolved", limit=20)
    assert pending["total"] == 0
    assert pending["events"] == []
    assert resolved["total"] == 1
    assert resolved["events"][0]["toolCallId"] == "same"


async def test_ledger_filter_bar_is_applied_server_side():
    state = _state()
    # host 匹配 hostName（优先级）或 hostId；tool 事件 hostName=生产主机。
    by_host = await load_ledger(state, "all", host="h1", limit=20)
    assert by_host["total"] == 2  # 两个 approval 投影 hostId=h1
    by_host_name = await load_ledger(state, "all", host="生产主机", limit=20)
    assert by_host_name["total"] == 1  # tool "same"
    missing = await load_ledger(state, "all", host="nope", limit=20)
    assert missing["total"] == 0
    assert missing["events"] == []
    by_source = await load_ledger(state, "all", source="Watcher", limit=20)
    assert by_source["total"] == 1  # 仅 tool "same" 的 decidedBy=watcher


async def test_ledger_rejects_unknown_range():
    with pytest.raises(ValueError, match="range_key"):
        await load_ledger(SimpleNamespace(), "30d")


async def test_ledger_rejects_unknown_view():
    with pytest.raises(ValueError, match="view"):
        await load_ledger(_state(), "all", view="watcher")
