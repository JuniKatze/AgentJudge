"""事后复核记录存储。

需要复核的调用按 ``review_priority`` 写入本队列,由安全审计员按目标复核时限消费
(排序/展示用目标,不自动强制执行):
- routine → 24h 内批量复核;urgent → 1h 内复核;critical → 即时 on-call。
存储独立于 audit 表(不触碰 HMAC 链),只保存复核所需的最小事实 + 引用。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from store.pg import get_pool, require_tables
from time_budget import REVIEW_SLA_SECONDS as _REVIEW_SLA_SECONDS
from .decision import normalize_review_priority

SLA_SECONDS = dict(_REVIEW_SLA_SECONDS)
RESOLUTIONS = frozenset({"confirmed", "rejected", "false_positive", "suggest_rule"})


class ReviewStore:
    """PostgreSQL 事后审计队列。"""

    async def init(self) -> None:
        await require_tables("review_items")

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
    ) -> dict | None:
        """入队一条待复核项。

        返回 ``{"created": bool, "item": row}``；同 tool_call_id 且仍 pending 时
        刷新字段并返回 ``created=False``；已 resolved 的调用返回 ``None``
        （不重复打开、不重复通知）。
        """
        priority = normalize_review_priority(priority)
        if not tool_call_id or priority == "none":
            return None
        due_at = datetime.now(timezone.utc) + timedelta(seconds=SLA_SECONDS[priority])
        pool = await get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "INSERT INTO review_items "
                "(tool_call_id, host_id, session_id, priority, decision, reason, "
                " severity, confidence, agent_trace, precontext, due_at) "
                "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9::jsonb,$10::jsonb,$11) "
                "ON CONFLICT (tool_call_id) DO UPDATE SET "
                "priority=EXCLUDED.priority, decision=EXCLUDED.decision, "
                "reason=EXCLUDED.reason, severity=EXCLUDED.severity, "
                "confidence=EXCLUDED.confidence, agent_trace=EXCLUDED.agent_trace, "
                "precontext=EXCLUDED.precontext, due_at=EXCLUDED.due_at, "
                "state='pending' WHERE review_items.state='pending' "
                "RETURNING (xmax = 0) AS created, *",
                tool_call_id, host_id, session_id, priority, decision,
                (reason or "")[:2000], severity, max(0.0, min(1.0, float(confidence))),
                json.dumps(agent_trace or [], ensure_ascii=False, default=str),
                json.dumps(precontext or {}, ensure_ascii=False, default=str),
                due_at,
            )
        if row is None:
            return None
        return {"created": bool(row["created"]), "item": self._row(dict(row))}

    async def list(
        self, state: str = "", priority: str = "", limit: int = 200,
        *, connection=None,
    ) -> list[dict]:
        """查询复核记录；待复核按 SLA 排序，历史记录按处置时间倒序。"""
        limit = max(1, min(1000, int(limit)))
        state = str(state or "").strip()
        if state not in {"", "pending", "resolved"}:
            raise ValueError("state must be pending or resolved")
        clauses: list[str] = []
        values: list[Any] = []
        if state:
            values.append(state)
            clauses.append(f"state=${len(values)}")
        if priority:
            values.append(priority)
            clauses.append(f"priority=${len(values)}")
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        values.append(limit)
        order = (
            "CASE WHEN state='pending' THEN 0 ELSE 1 END, "
            "CASE WHEN state='pending' THEN CASE priority "
            "WHEN 'critical' THEN 0 WHEN 'urgent' THEN 1 "
            "WHEN 'routine' THEN 2 ELSE 3 END ELSE 0 END, "
            "CASE WHEN state='pending' THEN due_at END ASC, "
            "resolved_at DESC NULLS LAST, created_at DESC"
        )
        executor = connection or await get_pool()
        rows = await executor.fetch(
            f"SELECT * FROM review_items{where} ORDER BY {order} LIMIT ${len(values)}", *values,
        )
        return [self._row(row) for row in rows]

    async def count(
        self, state: str = "", priority: str = "",
        *, connection=None,
    ) -> int:
        """窗口内复核记录总数（list 未取回的条数据此诚实报告）。"""
        state = str(state or "").strip()
        if state not in {"", "pending", "resolved"}:
            raise ValueError("state must be pending or resolved")
        clauses: list[str] = []
        values: list[Any] = []
        if state:
            values.append(state)
            clauses.append(f"state=${len(values)}")
        if priority:
            values.append(priority)
            clauses.append(f"priority=${len(values)}")
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        executor = connection or await get_pool()
        row = await executor.fetchrow(
            f"SELECT COUNT(*) AS n FROM review_items{where}", *values,
        )
        return int(row["n"] or 0)

    async def list_pending(
        self, priority: str = "", limit: int = 200,
    ) -> list[dict]:
        """兼容调用：只返回待复核记录。"""
        return await self.list(state="pending", priority=priority, limit=limit)

    async def for_tool_calls(
        self, tool_call_ids: list[str], *, connection=None,
    ) -> list[dict]:
        """Load only reviews related to one event-ledger page."""
        ids = sorted({str(value) for value in tool_call_ids if str(value)})
        if not ids:
            return []
        executor = connection or await get_pool()
        rows = await executor.fetch(
            "SELECT * FROM review_items WHERE tool_call_id=ANY($1::text[]) "
            "ORDER BY created_at DESC",
            ids,
        )
        return [self._row(row) for row in rows]

    async def resolve(
        self, tool_call_id: str, resolution: str, reviewer: str = "",
        note: str = "",
    ) -> dict | None:
        """审计员处置一项复核;resolution ∈ {confirmed, rejected, false_positive, suggest_rule}。"""
        resolution = str(resolution or "confirmed")[:64]
        if resolution not in RESOLUTIONS:
            raise ValueError("unsupported review resolution")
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
