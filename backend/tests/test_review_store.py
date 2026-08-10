"""事后审计队列(review_items)单元测试。"""

import pytest

from store.pg import get_pool
from supervision.review_store import ReviewStore


async def test_enqueue_list_resolve_roundtrip():
    store = ReviewStore()
    await store.init()
    first = await store.enqueue(
        tool_call_id="call-r1", host_id="host-a", session_id="sess-1",
        priority="urgent", decision="allow", reason="守卫亮灯后放行",
        severity="medium", confidence=0.55,
        agent_trace=[{"iteration": 1, "role": "tool_call", "content": "check_dataflow"}],
        precontext={"rules_inspect_hits": [{"rule_id": "r1"}]},
    )
    assert first is not None and first["created"] is True
    pending = await store.list_pending()
    assert len(pending) == 1
    item = pending[0]
    assert item["tool_call_id"] == "call-r1"
    assert item["priority"] == "urgent"
    assert item["decision"] == "allow"
    assert item["agent_trace"][0]["role"] == "tool_call"
    assert item["precontext"]["rules_inspect_hits"][0]["rule_id"] == "r1"
    assert item["due_at"] > item["created_at"]

    # 幂等:重复入队只刷新,不产生第二行。
    updated = await store.enqueue(
        tool_call_id="call-r1", host_id="host-a", session_id="sess-1",
        priority="critical", decision="deny", reason="升级",
    )
    assert updated is not None and updated["created"] is False
    assert len(await store.list_pending()) == 1

    resolved = await store.resolve(
        "call-r1", "confirmed", reviewer="audit-1", note="复核通过",
    )
    assert resolved is not None and resolved["resolution"] == "confirmed"
    assert resolved["resolved_by"] == "audit-1"
    assert await store.list_pending() == []
    history = await store.list(state="resolved")
    assert [item["tool_call_id"] for item in history] == ["call-r1"]
    assert history[0]["note"] == "复核通过"
    assert [item["tool_call_id"] for item in await store.list()] == ["call-r1"]
    # 已处理条目不可重新打开，也不应触发重复通知。
    assert await store.enqueue(tool_call_id="call-r1", priority="critical") is None
    assert await store.resolve("call-r1", "confirmed") is None  # 已处理不可重复处置


async def test_rejects_unknown_resolution():
    store = ReviewStore()
    await store.init()
    await store.enqueue(tool_call_id="call-invalid-resolution", priority="urgent")
    with pytest.raises(ValueError, match="unsupported review resolution"):
        await store.resolve("call-invalid-resolution", "approve_anything")
    assert len(await store.list_pending()) == 1


async def test_list_sorted_by_priority_and_due():
    store = ReviewStore()
    await store.init()
    await store.enqueue(tool_call_id="c-routine", priority="routine", decision="allow")
    await store.enqueue(tool_call_id="c-critical", priority="critical", decision="deny")
    await store.enqueue(tool_call_id="c-urgent", priority="urgent", decision="allow")
    rows = await store.list_pending()
    assert [r["tool_call_id"] for r in rows] == ["c-critical", "c-urgent", "c-routine"]

    urgent = await store.list_pending(priority="urgent")
    assert [r["tool_call_id"] for r in urgent] == ["c-urgent"]


async def test_count_reflects_window_not_fetched_page():
    store = ReviewStore()
    await store.init()
    assert await store.count() == 0
    for index in range(3):
        await store.enqueue(tool_call_id=f"cnt-{index}", priority="routine")
    assert await store.count() == 3
    assert await store.count(state="pending") == 3
    assert await store.count(state="resolved") == 0
    assert await store.count(priority="urgent") == 0
    await store.resolve("cnt-0", "confirmed")
    assert await store.count(state="pending") == 2
    assert await store.count(state="resolved") == 1
    # 过滤条件组合与 list 窗口一致。
    assert len(await store.list(state="pending", limit=1)) < await store.count(state="pending")


async def test_resolved_history_sorted_by_resolution_time_not_priority():
    store = ReviewStore()
    await store.init()
    await store.enqueue(tool_call_id="resolved-critical", priority="critical")
    await store.enqueue(tool_call_id="resolved-routine", priority="routine")
    await store.resolve("resolved-critical", "confirmed")
    await store.resolve("resolved-routine", "confirmed")

    pool = await get_pool()
    await pool.execute(
        "UPDATE review_items SET resolved_at = CASE tool_call_id "
        "WHEN 'resolved-critical' THEN NOW() - INTERVAL '1 hour' "
        "ELSE NOW() END WHERE tool_call_id IN ('resolved-critical', 'resolved-routine')"
    )

    rows = await store.list(state="resolved")
    assert [row["tool_call_id"] for row in rows] == [
        "resolved-routine", "resolved-critical",
    ]
