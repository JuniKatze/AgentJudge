"""Seed identifiable nonempty records for the CI backup/restore drill."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from audit.store import AuditStore
from setting.service import ConfigStore
from store.migrations import migrate
from store.pg import close_pool, get_pool
from supervision.approval_store import ApprovalState, ApprovalStateStore
from supervision.review_store import ReviewStore


async def main() -> None:
    await migrate()
    config = ConfigStore()
    await config.init()
    audit = AuditStore()
    approvals = ApprovalStateStore()
    reviews = ReviewStore()
    await audit.init()
    await approvals.init()
    await reviews.init()
    pool = await get_pool()
    async with pool.acquire() as connection:
        await connection.execute(
            "UPDATE config_global SET "
            "config=jsonb_set(config, '{notify,publicBaseUrl}', $1::jsonb, true), "
            "version=version+1 WHERE id=1",
            json.dumps("https://restore-drill.invalid/fixture"),
        )

    session_id = "restore-drill-session"
    for index, action in enumerate(("allow", "deny", "deny"), 1):
        await audit.record({
            "session_id": session_id,
            "host_id": "restore-drill-host",
            "host_name": "Restore Drill",
            "agent_id": "restore-drill-agent",
            "tool_call_id": f"restore-drill-call-{index}",
            "ts": f"2026-08-11T00:00:0{index}Z",
            "tool_name": "read" if index == 1 else "exec",
            "args": json.dumps({"marker": f"restore-{index}"}),
            "watcher_decision": action,
            "severity": "low" if action == "allow" else "high",
            "confidence": 1.0,
            "watcher_reason": "restore drill fixture",
            "watcher_reasoning": "",
            "final_action": action,
            "final_reason": "restore drill fixture",
            "decided_by": "watcher",
            "review_priority": "urgent" if action == "deny" else "none",
        })

    await approvals.reserve(
        "restore-drill-host", "restore-drill-call-2",
        context={"session_id": session_id, "marker": "restore-decision"},
        request_event={"type": "approval_request"},
    )
    await approvals.transition(
        "restore-drill-host", "restore-drill-call-2", ApprovalState.EVALUATING,
        actor="restore-drill",
    )
    await approvals.transition(
        "restore-drill-host", "restore-drill-call-2", ApprovalState.DECIDED,
        outcome="deny", actor="watcher", reason="restore drill decision",
        decision_id="restore-drill-decision",
    )
    await approvals.transition(
        "restore-drill-host", "restore-drill-call-2", ApprovalState.CLOSED,
        outcome="deny", actor="pointer", delivery_status="applied",
    )
    await reviews.enqueue(
        tool_call_id="restore-drill-call-2",
        host_id="restore-drill-host", session_id=session_id,
        priority="urgent", decision="deny", reason="restore drill review",
        severity="high", confidence=1.0,
    )
    await reviews.resolve(
        "restore-drill-call-2", "confirmed",
        reviewer="restore-drill-auditor", note="fixture verified",
    )
    integrity = await audit.verify_integrity()
    if not integrity.get("ok") or integrity.get("verified") != 3:
        raise RuntimeError("restore fixture audit chain did not verify")
    print("restore fixture seeded: config, session, 3 audit rows, decision, review")
    await close_pool()


if __name__ == "__main__":
    asyncio.run(main())
