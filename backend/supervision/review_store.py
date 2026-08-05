"""事后审计队列(review queue) —— v2 二态化的审计员工作台数据源。

watcher agent 不再产生实时 ask,而是把需要复核的调用按 ``review_priority``
写入本队列,由安全审计员按 SLA 消费:
- routine  → 24h 内批量复核
- urgent   → 1h 内复核
- critical → 即时 on-call(触发告警;本阶段先保证队列可见)

存储独立于 audit 表(不触碰 HMAC 链),只保存复核所需的最小事实 + 引用。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from store.pg import get_pool

_SCHEMA = """
CREATE TABLE IF NOT EXISTS review_items (
    id             BIGSERIAL PRIMARY KEY,
    tool_call_id   TEXT NOT NULL UNIQUE,
    host_id        TEXT NOT NULL DEFAULT '',
    session_id     TEXT NOT NULL DEFAULT '',
    priority       TEXT NOT NULL DEFAULT 'routine',
    state          TEXT NOT NULL DEFAULT 'pending',
    decision       TEXT NOT NULL DEFAULT '',
    reason         TEXT NOT NULL DEFAULT '',
    severity       TEXT NOT NULL DEFAULT 'medium',
    confidence     DOUBLE PRECISION NOT NULL DEFAULT 0,
    agent_trace    JSONB NOT NULL DEFAULT '[]'::jsonb,
    precontext     JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    due_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    resolved_by    TEXT NOT NULL DEFAULT '',
    resolution     TEXT NOT NULL DEFAULT '',
    note           TEXT NOT NULL DEFAULT '',
    resolved_at    TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_review_items_pending
ON review_items(state, priority, due_at);
"""

SLA_SECONDS = {
    "routine": 24 * 3600,
    "urgent": 3600,
    "critical": 15 * 60,
}


class ReviewStore:
    """PostgreSQL 事后审计队列。"""

    async def init(self) -> None:
        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(_SCHEMA)

    async def enqueue(
        self,
        *,
        tool_call_id: str,
        host_id: str = "",
        session_id: str = "",
        priority: str = "routine",
        decision: str = "",
        reason: str = "",
        severity: str = "medium",
        confidence: float = 0.0,
        agent_trace: list | None = None,
        precontext: dict | None = None,
    ) -> bool:
        """入队一条待复核项;同 tool_call_id 幂等(重复写入只刷新字段)。"""
        if not tool_call_id or priority not in SLA_SECONDS:
            return False
        priority = priority if priority in SLA_SECONDS else "routine"
        due_at = datetime.now(timezone.utc) + timedelta(seconds=SLA_SECONDS[priority])
        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO review_items "
                "(tool_call_id, host_id, session_id, priority, decision, reason, "
                " severity, confidence, agent_trace, precontext, due_at) "
                "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9::jsonb,$10::jsonb,$11) "
                "ON CONFLICT (tool_call_id) DO UPDATE SET "
                "priority=EXCLUDED.priority, decision=EXCLUDED.decision, "
                "reason=EXCLUDED.reason, severity=EXCLUDED.severity, "
                "confidence=EXCLUDED.confidence, agent_trace=EXCLUDED.agent_trace, "
                "precontext=EXCLUDED.precontext, due_at=EXCLUDED.due_at, "
                "state='pending' WHERE review_items.state='pending'",
                tool_call_id, host_id, session_id, priority, decision,
                (reason or "")[:2000], severity, max(0.0, min(1.0, float(confidence))),
                json.dumps(agent_trace or [], ensure_ascii=False, default=str),
                json.dumps(precontext or {}, ensure_ascii=False, default=str),
                due_at,
            )
        return True

    async def list_pending(
        self, priority: str = "", limit: int = 200,
    ) -> list[dict]:
        """待复核列表(按优先级、截止时间排序,未处理的 critical 优先)。"""
        limit = max(1, min(1000, int(limit)))
        pool = await get_pool()
        order = "CASE priority WHEN 'critical' THEN 0 WHEN 'urgent' THEN 1 WHEN 'routine' THEN 2 ELSE 3 END, due_at"
        if priority:
            rows = await pool.fetch(
                f"SELECT * FROM review_items WHERE state='pending' AND priority=$1 "
                f"ORDER BY {order} LIMIT $2",
                priority, limit,
            )
        else:
            rows = await pool.fetch(
                f"SELECT * FROM review_items WHERE state='pending' "
                f"ORDER BY {order} LIMIT $1",
                limit,
            )
        return [self._row(row) for row in rows]

    async def resolve(
        self, tool_call_id: str, resolution: str, reviewer: str = "",
        note: str = "",
    ) -> dict | None:
        """审计员处置一项复核;resolution ∈ {confirmed, rejected, false_positive, suggest_rule}。"""
        resolution = str(resolution or "confirmed")[:64]
        pool = await get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "UPDATE review_items SET state='resolved', resolution=$2, "
                "resolved_by=$3, note=$4, resolved_at=NOW() "
                "WHERE tool_call_id=$1 AND state='pending' RETURNING *",
                tool_call_id, resolution, str(reviewer or "")[:128], str(note or "")[:2000],
            )
        return self._row(row) if row else None

    @staticmethod
    def _row(row: Any) -> dict:
        def _load(value: Any, default):
            if isinstance(value, str):
                try:
                    return json.loads(value)
                except json.JSONDecodeError:
                    return default
            return value if value is not None else default

        return {
            "id": row["id"],
            "tool_call_id": row["tool_call_id"],
            "host_id": row["host_id"],
            "session_id": row["session_id"],
            "priority": row["priority"],
            "state": row["state"],
            "decision": row["decision"],
            "reason": row["reason"],
            "severity": row["severity"],
            "confidence": row["confidence"],
            "agent_trace": _load(row["agent_trace"], []),
            "precontext": _load(row["precontext"], {}),
            "created_at": row["created_at"].isoformat() if row["created_at"] else "",
            "due_at": row["due_at"].isoformat() if row["due_at"] else "",
            "resolved_by": row["resolved_by"],
            "resolution": row["resolution"],
            "note": row["note"],
            "resolved_at": row["resolved_at"].isoformat() if row["resolved_at"] else "",
        }
