"""Database-backed release evidence for indexed event-ledger pagination."""

import time
from types import SimpleNamespace

import pytest

from api.ledger import load_ledger
from audit.store import AuditStore
from store.pg import get_pool
from supervision.approval_store import ApprovalStateStore
from supervision.review_store import ReviewStore


@pytest.mark.slow
async def test_large_ledger_uses_keyset_indexes_with_bounded_latency():
    pool = await get_pool()
    async with pool.acquire() as connection:
        await connection.execute(
            "INSERT INTO tool_calls "
            "(session_id,session_seq,host_id,tool_call_id,ts,ts_at,tool_name,args,final_action) "
            "SELECT 'load-tool-'||n,1,'load-host','load-call-'||n,"
            "NOW()::text,NOW()-(n||' milliseconds')::interval,'exec','{}','allow' "
            "FROM generate_series(1,12000) AS n"
        )
        await connection.execute(
            "INSERT INTO model_runs "
            "(session_id,host_id,run_id,ts,ts_at,phase,provider,model) "
            "SELECT 'load-model-'||n,'load-host','load-run-'||n,NOW()::text,"
            "NOW()-(n||' milliseconds')::interval,'start','test','model' "
            "FROM generate_series(1,8000) AS n"
        )
        async with connection.transaction():
            await connection.execute("SET LOCAL enable_seqscan=off")
            plan_rows = await connection.fetch(
                "EXPLAIN SELECT id FROM tool_calls "
                "WHERE ts_at >= NOW()-INTERVAL '7 days' AND ts_at <= NOW() "
                "ORDER BY ts_at DESC,id DESC LIMIT 201"
            )
        plan = "\n".join(str(row[0]) for row in plan_rows)
        assert "idx_tool_calls_ledger" in plan

    state = SimpleNamespace(
        audit=AuditStore(),
        approval_store=ApprovalStateStore(),
        review_store=ReviewStore(),
    )
    started = time.perf_counter()
    first = await load_ledger(state, "7d", limit=200)
    elapsed = time.perf_counter() - started
    assert first["available"] == 20000
    assert first["count"] == 200
    assert first["truncated"] is True
    assert first["next_cursor"]
    assert elapsed < 3.0

    second = await load_ledger(
        state, "7d", limit=200, cursor=first["next_cursor"],
    )
    first_keys = {(event["kind"], event.get("toolCallId") or event.get("runId"))
                  for event in first["events"]}
    second_keys = {(event["kind"], event.get("toolCallId") or event.get("runId"))
                   for event in second["events"]}
    assert first_keys.isdisjoint(second_keys)
