"""Persistent supervision approval state and transition history."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any

from store.pg import get_pool


class ApprovalState(StrEnum):
    RECEIVED = "received"
    EVALUATING = "evaluating"
    DECIDED = "decided"
    CLOSED = "closed"
    FAILED = "failed"


OPEN_STATES = {
    ApprovalState.RECEIVED,
    ApprovalState.EVALUATING,
    ApprovalState.DECIDED,
}
TERMINAL_STATES = {ApprovalState.CLOSED, ApprovalState.FAILED}
_ALLOWED_TRANSITIONS = {
    ApprovalState.RECEIVED: {
        ApprovalState.EVALUATING, ApprovalState.DECIDED,
        ApprovalState.CLOSED, ApprovalState.FAILED,
    },
    ApprovalState.EVALUATING: {
        ApprovalState.DECIDED, ApprovalState.CLOSED, ApprovalState.FAILED,
    },
    ApprovalState.DECIDED: {
        ApprovalState.DECIDED, ApprovalState.CLOSED, ApprovalState.FAILED,
    },
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS approval_states (
    host_id        TEXT NOT NULL,
    tool_call_id   TEXT NOT NULL,
    state          TEXT NOT NULL,
    version        BIGINT NOT NULL DEFAULT 1,
    context        JSONB NOT NULL DEFAULT '{}'::jsonb,
    request_event  JSONB NOT NULL DEFAULT '{}'::jsonb,
    rule           JSONB NOT NULL DEFAULT '{}'::jsonb,
    outcome        TEXT NOT NULL DEFAULT '',
    decided_by     TEXT NOT NULL DEFAULT '',
    reason         TEXT NOT NULL DEFAULT '',
    decision_id    TEXT NOT NULL DEFAULT '',
    delivery_status TEXT NOT NULL DEFAULT '',
    created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (host_id, tool_call_id)
);
CREATE INDEX IF NOT EXISTS idx_approval_states_open
ON approval_states(state, updated_at DESC);

CREATE TABLE IF NOT EXISTS approval_state_changes (
    id             BIGSERIAL PRIMARY KEY,
    host_id        TEXT NOT NULL,
    tool_call_id   TEXT NOT NULL,
    from_state     TEXT NOT NULL DEFAULT '',
    to_state       TEXT NOT NULL,
    version        BIGINT NOT NULL,
    actor          TEXT NOT NULL DEFAULT '',
    reason         TEXT NOT NULL DEFAULT '',
    created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_approval_state_changes_call
ON approval_state_changes(host_id, tool_call_id, id);
"""


def _json(value: Any) -> str:
    return json.dumps(value or {}, ensure_ascii=False, default=str)


def serializable_context(context: dict | None) -> dict:
    """Remove process-local clocks while retaining data needed after restart."""
    source = context or {}
    clean = {key: value for key, value in source.items() if not key.startswith("_")}
    if isinstance(source.get("_dlp_config"), dict):
        clean["dlp_config"] = source["_dlp_config"]
    return clean


class ApprovalStateStore:
    async def init(self) -> None:
        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(_SCHEMA)

    async def reserve(
        self, host_id: str, tool_call_id: str, *,
        context: dict | None = None, request_event: dict | None = None,
    ) -> dict | None:
        """Atomically reserve protocol-v1's globally ambiguous call ID."""
        if not host_id or not tool_call_id:
            raise ValueError("approval reservation requires host_id and tool_call_id")
        pool = await get_pool()
        async with pool.acquire() as conn, conn.transaction():
            await conn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
                f"approval-call:{tool_call_id}",
            )
            existing = await conn.fetchval(
                "SELECT EXISTS(SELECT 1 FROM approval_states WHERE tool_call_id=$1)",
                tool_call_id,
            )
            if existing:
                return None
            row = await conn.fetchrow(
                "INSERT INTO approval_states "
                "(host_id,tool_call_id,state,version,context,request_event) "
                "VALUES ($1,$2,'received',1,$3::jsonb,$4::jsonb) RETURNING *",
                host_id, tool_call_id,
                _json(serializable_context(context)), _json(request_event),
            )
            await conn.execute(
                "INSERT INTO approval_state_changes "
                "(host_id,tool_call_id,from_state,to_state,version) "
                "VALUES ($1,$2,'','received',1)",
                host_id, tool_call_id,
            )
        return self._normalise(dict(row))

    async def transition(
        self,
        host_id: str,
        tool_call_id: str,
        to_state: str | ApprovalState,
        *,
        context: dict | None = None,
        request_event: dict | None = None,
        rule: dict | None = None,
        outcome: str = "",
        actor: str = "",
        reason: str = "",
        decision_id: str = "",
        delivery_status: str = "",
    ) -> dict:
        if not host_id or not tool_call_id:
            raise ValueError("approval state requires host_id and tool_call_id")
        try:
            target = ApprovalState(to_state)
        except ValueError:
            raise ValueError(f"invalid approval state: {to_state}")
        pool = await get_pool()
        async with pool.acquire() as conn, conn.transaction():
            current = await conn.fetchrow(
                "SELECT * FROM approval_states WHERE host_id=$1 AND tool_call_id=$2 FOR UPDATE",
                host_id, tool_call_id,
            )
            from_state = str(current["state"] if current else "")
            # 终态不可被任何迟到消息重开或覆盖(closed→closed / closed→failed 均拒绝)。
            if current and from_state in TERMINAL_STATES:
                return self._normalise(dict(current))
            if current:
                current_state = ApprovalState(from_state)
                if target not in _ALLOWED_TRANSITIONS[current_state]:
                    raise ValueError(
                        f"invalid approval transition: {current_state.value} -> {target.value}"
                    )
            version = int(current["version"] if current else 0) + 1
            row = await conn.fetchrow(
                "INSERT INTO approval_states "
                "(host_id,tool_call_id,state,version,context,request_event,rule,"
                " outcome,decided_by,reason,decision_id,delivery_status,updated_at) "
                "VALUES ($1,$2,$3,$4,$5::jsonb,$6::jsonb,$7::jsonb,$8,$9,$10,$11,$12,NOW()) "
                "ON CONFLICT (host_id,tool_call_id) DO UPDATE SET "
                "state=EXCLUDED.state,version=EXCLUDED.version,"
                "context=CASE WHEN $13 THEN EXCLUDED.context ELSE approval_states.context END,"
                "request_event=CASE WHEN $14 THEN EXCLUDED.request_event ELSE approval_states.request_event END,"
                "rule=CASE WHEN $15 THEN EXCLUDED.rule ELSE approval_states.rule END,"
                "outcome=CASE WHEN EXCLUDED.outcome<>'' THEN EXCLUDED.outcome ELSE approval_states.outcome END,"
                "decided_by=CASE WHEN EXCLUDED.decided_by<>'' THEN EXCLUDED.decided_by ELSE approval_states.decided_by END,"
                "reason=CASE WHEN EXCLUDED.reason<>'' THEN EXCLUDED.reason ELSE approval_states.reason END,"
                "decision_id=CASE WHEN EXCLUDED.decision_id<>'' THEN EXCLUDED.decision_id ELSE approval_states.decision_id END,"
                "delivery_status=CASE WHEN EXCLUDED.delivery_status<>'' THEN EXCLUDED.delivery_status ELSE approval_states.delivery_status END,"
                "updated_at=NOW() RETURNING *",
                host_id, tool_call_id, target.value, version,
                _json(serializable_context(context)), _json(request_event),
                _json(rule), outcome, actor,
                reason[:1000], decision_id, delivery_status,
                context is not None, request_event is not None,
                rule is not None,
            )
            if from_state != target.value:
                await conn.execute(
                    "INSERT INTO approval_state_changes "
                    "(host_id,tool_call_id,from_state,to_state,version,actor,reason) "
                    "VALUES ($1,$2,$3,$4,$5,$6,$7)",
                    host_id, tool_call_id, from_state, target.value, version,
                    actor, reason[:1000],
                )
        return self._normalise(dict(row))

    async def get(self, host_id: str, tool_call_id: str) -> dict | None:
        pool = await get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT * FROM approval_states WHERE host_id=$1 AND tool_call_id=$2",
                host_id, tool_call_id,
            )
        return self._normalise(dict(row)) if row else None

    async def open_for_host(self, host_id: str) -> list[dict]:
        pool = await get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT * FROM approval_states WHERE host_id=$1 AND state=ANY($2::text[]) "
                "ORDER BY created_at", host_id, list(OPEN_STATES),
            )
        return [self._normalise(dict(row)) for row in rows]

    async def list(self, state: str = "", limit: int = 200) -> list[dict]:
        pool = await get_pool()
        async with pool.acquire() as conn:
            if state:
                rows = await conn.fetch(
                    "SELECT * FROM approval_states WHERE state=$1 ORDER BY updated_at DESC LIMIT $2",
                    state, max(1, min(2000, int(limit))),
                )
            else:
                rows = await conn.fetch(
                    "SELECT * FROM approval_states ORDER BY updated_at DESC LIMIT $1",
                    max(1, min(2000, int(limit))),
                )
        return [self._normalise(dict(row)) for row in rows]

    async def state_counts(self) -> dict[str, int]:
        """Low-cardinality approval metrics without loading event payloads."""
        pool = await get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT state, COUNT(*) AS count FROM approval_states GROUP BY state"
            )
        return {str(row["state"]): int(row["count"]) for row in rows}

    async def history(self, host_id: str, tool_call_id: str) -> list[dict]:
        pool = await get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT * FROM approval_state_changes WHERE host_id=$1 AND tool_call_id=$2 ORDER BY id",
                host_id, tool_call_id,
            )
        return [self._normalise(dict(row)) for row in rows]

    @staticmethod
    def _normalise(row: dict) -> dict:
        for key in ("context", "request_event", "rule"):
            value = row.get(key)
            if isinstance(value, str):
                try:
                    row[key] = json.loads(value)
                except json.JSONDecodeError:
                    row[key] = {}
        for key in ("created_at", "updated_at"):
            value = row.get(key)
            if isinstance(value, datetime):
                row[key] = value.astimezone(timezone.utc).isoformat()
        return row
