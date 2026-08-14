"""Runtime-history and KPI queries for the PostgreSQL audit store."""

import json
from datetime import datetime, timezone

from store.pg import get_pool
from . import queries_pg as Q

_DETERMINISTIC_GATES = ("rules", "scanner", "honeytoken", "contract", "dataflow")
_RELIABLE_SOURCES = ("plugin", "run_map")


def _percentile(sorted_vals: list, q: float) -> int | None:
    """Return the nearest-rank percentile, or None for an empty list."""
    if not sorted_vals:
        return None
    idx = max(0, min(len(sorted_vals) - 1, round(q * (len(sorted_vals) - 1))))
    return int(sorted_vals[idx])


class AuditRuntimeQueriesMixin:
    """Project stored audit facts into runtime history and operational KPIs."""

    async def recent_tool_events(
        self, since, limit: int = 500, *, connection=None,
        before: tuple[datetime, int] | None = None,
        until: datetime | None = None,
    ) -> list[dict]:
        """Return persisted, resolved tool approvals for runtime history replay."""
        if connection is not None:
            rows = await connection.fetch(
                Q.Q_RECENT_TOOL_EVENTS, since, max(1, min(limit, 50000)),
                before[0] if before else None, before[1] if before else 0,
                until or datetime.now(timezone.utc),
            )
        else:
            pool = await get_pool()
            async with pool.acquire() as conn:
                rows = await conn.fetch(
                    Q.Q_RECENT_TOOL_EVENTS, since, max(1, min(limit, 5000)),
                    before[0] if before else None, before[1] if before else 0,
                    until or datetime.now(timezone.utc),
                )

        events = []
        for raw in rows:
            row = dict(raw)
            delivery_status = row.get("delivery_status")
            args = row.get("args") or ""
            try:
                params = json.loads(args)
            except (TypeError, json.JSONDecodeError):
                params = {"value": args}
            event_id = row.get("tool_call_id") or f"audit-{row['id']}"
            rule_versions = row.get("rule_versions") or []
            if isinstance(rule_versions, str):
                try:
                    rule_versions = json.loads(rule_versions)
                except json.JSONDecodeError:
                    rule_versions = []
            events.append({
                "kind": "tool",
                "toolCallId": event_id,
                "hostId": row.get("host_id") or "",
                "hostName": row.get("host_name") or "",
                "groupId": row.get("group_id") or "",
                "groupName": row.get("group_name") or row.get("group_id") or "",
                "principal": row.get("agent_id") or "",
                "toolName": row.get("tool_name") or "",
                "params": params,
                "sessionId": row.get("session_id") or "",
                "sessionSource": row.get("session_source") or "",
                "timestamp": row.get("ts") or "",
                "status": "resolved",
                "analysis": {
                    "decision": row.get("watcher_decision") or "",
                    "severity": row.get("severity") or "low",
                    "confidence": row.get("confidence"),
                    "reason": row.get("watcher_reason") or "",
                    "reasoning": row.get("watcher_reasoning") or "",
                    "watcherDecision": row.get("watcher_decision") or "",
                },
                "rule": {"id": row.get("rule_hit")} if row.get("rule_hit") else None,
                "ruleHit": row.get("rule_hit") or "",
                "configVersion": row.get("config_version") or "",
                "ruleVersions": rule_versions,
                "decision": row.get("final_action") or "deny",
                "decisionReason": row.get("final_reason") or "",
                "decidedBy": row.get("decided_by") or "",
                "auto": row.get("decided_by") not in ("operator", ""),
                "durationMs": row.get("gate_latency_ms"),
                "deliveryAcknowledged": (
                    None if delivery_status is None else delivery_status != "unconfirmed"
                ),
                "deliveryApplied": (
                    None if delivery_status is None else delivery_status == "applied"
                ),
                "deliveryReason": row.get("delivery_reason") or "",
                "createdAt": int(row["id"]),
            })
        return events

    async def recent_model_events(
        self, since, limit: int = 500, *, connection=None,
        before: tuple[datetime, int] | None = None,
        until: datetime | None = None,
    ) -> list[dict]:
        """Return persisted model invocations for runtime history replay."""
        if connection is not None:
            rows = await connection.fetch(
                Q.Q_RECENT_MODEL_EVENTS, since, max(1, min(limit, 50000)),
                before[0] if before else None, before[1] if before else 0,
                until or datetime.now(timezone.utc),
            )
        else:
            pool = await get_pool()
            async with pool.acquire() as conn:
                rows = await conn.fetch(
                    Q.Q_RECENT_MODEL_EVENTS, since, max(1, min(limit, 5000)),
                    before[0] if before else None, before[1] if before else 0,
                    until or datetime.now(timezone.utc),
                )

        events = []
        for raw in rows:
            row = dict(raw)
            events.append({
                "kind": "api",
                "runId": row.get("run_id") or f"model-{row['id']}",
                "hostId": row.get("host_id") or "",
                "hostName": row.get("host_name") or "",
                "groupId": row.get("group_id") or "",
                "groupName": row.get("group_name") or row.get("group_id") or "",
                "principal": row.get("principal") or row.get("agent_id") or "",
                "sessionId": row.get("session_id") or "",
                "provider": row.get("provider") or "未知提供方",
                "model": row.get("model") or "未知模型",
                "intent": row.get("intent") or "",
                "timestamp": row.get("ts") or "",
                "outcome": row.get("end_outcome") or "running",
                "durationMs": row.get("end_duration_ms"),
                "createdAt": int(row["id"]),
            })
        return events

    async def note_eval_run(self, corpus_version: str, recall: float, fpr: float,
                            n_positive: int, n_negative: int, ran_at: str = "") -> None:
        """Write one corpus regression snapshot (called by the offline eval runner)."""
        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                Q.Q_EVAL_RUN_INSERT,
                corpus_version, recall, fpr, n_positive, n_negative, ran_at,
            )

    async def latest_eval(self) -> dict | None:
        """Return the latest corpus regression scores, if available."""
        pool = await get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(Q.Q_LATEST_EVAL)
        return dict(row) if row else None

    async def eval_online(self, host_id: str | None = None) -> dict:
        """Return online gate, session mapping, latency, and call-count KPIs."""
        empty = {"n_calls": 0, "gate_preempt_rate": 0.0,
                 "session_map_success_rate": 0.0,
                 "gate_latency_p50_ms": None, "gate_latency_p95_ms": None}
        pool = await get_pool()
        async with pool.acquire() as conn:
            gates = list(_DETERMINISTIC_GATES)
            autos = gates + ["watcher", "policy"]

            if host_id:
                n_calls = await conn.fetchval(Q.Q_TOOL_CALLS_COUNT_BY_HOST, host_id)
            else:
                n_calls = await conn.fetchval(Q.Q_TOOL_CALLS_COUNT)
            if not n_calls:
                return empty

            if host_id:
                auto = await conn.fetchval(Q.Q_TOOL_CALLS_COUNT_BY_DECIDED_AND_HOST, autos, host_id)
                preempt = await conn.fetchval(Q.Q_TOOL_CALLS_COUNT_BY_DECIDED_AND_HOST, gates, host_id)
                mapped_total = await conn.fetchval(Q.Q_TOOL_CALLS_MAPPED_TOTAL_BY_HOST, host_id)
                mapped_ok = await conn.fetchval(
                    Q.Q_TOOL_CALLS_MAPPED_OK_BY_HOST, list(_RELIABLE_SOURCES), host_id,
                )
                lat_rows = await conn.fetch(Q.Q_GATE_LATENCY_BY_HOST, gates, host_id)
            else:
                auto = await conn.fetchval(Q.Q_TOOL_CALLS_COUNT_BY_DECIDED, autos)
                preempt = await conn.fetchval(Q.Q_TOOL_CALLS_COUNT_BY_DECIDED, gates)
                mapped_total = await conn.fetchval(Q.Q_TOOL_CALLS_MAPPED_TOTAL)
                mapped_ok = await conn.fetchval(
                    Q.Q_TOOL_CALLS_MAPPED_OK, list(_RELIABLE_SOURCES),
                )
                lat_rows = await conn.fetch(Q.Q_GATE_LATENCY, gates)

        lats = sorted(r["gate_latency_ms"] for r in lat_rows)
        return {
            "n_calls": n_calls,
            "gate_preempt_rate": round(preempt / auto, 4) if auto else 0.0,
            "session_map_success_rate": round(mapped_ok / mapped_total, 4) if mapped_total else 0.0,
            "gate_latency_p50_ms": _percentile(lats, 0.5),
            "gate_latency_p95_ms": _percentile(lats, 0.95),
        }

    async def alerts(self, limit: int = 100, host_id: str | None = None) -> dict:
        """Return recent non-blocking alerts, newest first, plus the true total.

        ``total`` is the whole-set count (ignoring ``limit``), so dashboards can
        distinguish "we capped the list" from "there really are N alerts".
        """
        limit = max(1, min(int(limit), 500))
        pool = await get_pool()
        async with pool.acquire() as conn:
            if host_id:
                rows = await conn.fetch(Q.Q_ALERTS_BY_HOST, host_id, limit)
                total = await conn.fetchval(
                    "SELECT COUNT(*) FROM alerts WHERE host_id = $1", host_id,
                )
            else:
                rows = await conn.fetch(Q.Q_ALERTS_ALL, limit)
                total = await conn.fetchval("SELECT COUNT(*) FROM alerts")
        return {"alerts": [dict(r) for r in rows], "total": int(total or 0)}
