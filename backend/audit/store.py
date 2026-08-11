"""PostgreSQL-backed audit log + statistics: per-session tamper-evident HMAC
chain with tip anchors in the ``audit_tips`` table, async via ``store.pg``."""

import asyncio
import hashlib
import hmac
import json
import os
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from contextlib import asynccontextmanager

import asyncpg

from log import get_logger
from store.pg import get_pool, require_tables
from . import anchor as external_anchor
from . import queries_pg as Q
from .queries_pg import AUTOMATED_DECIDERS_SET as _AUTOMATED_DECIDERS_SET

_log = get_logger(__name__)

# Load DDL schema from sibling file.
# Deterministic gates — counted for preempt rate numerator and latency percentiles.
_DETERMINISTIC_GATES = ("rules", "scanner", "honeytoken", "contract", "dataflow")
# Reliable session sources — counted for mapping success rate numerator.
_RELIABLE_SOURCES = ("plugin", "run_map")

_TOOL_COLS_V1 = (
    "session_id", "host_id", "host_name", "ts", "tool_name", "args",
    "rule_hit", "watcher_decision", "severity", "confidence", "watcher_reason",
    "watcher_reasoning", "final_action", "final_reason", "decided_by",
)
_TOOL_COLS_V2 = _TOOL_COLS_V1 + (
    "tool_call_id", "session_source", "gate_latency_ms", "group_id",
    "config_version", "rule_versions",
)
_TOOL_COLS_V3 = _TOOL_COLS_V2 + (
    "review_priority", "agent_trace",
)

# 4 类事件的时序排序键:同一时刻 model_run < tool_call < decision < dataflow_edge。
_KIND_ORDER = {"model_run": 0, "tool_call": 1, "decision": 2, "delivery": 3, "dataflow_edge": 4}
_BACKEND_DIR = Path(__file__).resolve().parents[1]
_ANCHOR_ADVISORY_KEY = "agentjudge:audit-anchor"


def _audit_key_file() -> tuple[Path, bool]:
    """Return the audit key path and whether AgentJudge may create it.

    An explicit key file is treated as an externally managed secret and must
    already exist. The development fallback lives under backend/data regardless
    of the process working directory.
    """
    explicit = os.environ.get("AGENTJUDGE_AUDIT_HMAC_KEY_FILE", "").strip()
    if explicit:
        path = Path(explicit).expanduser()
        if not path.is_absolute():
            path = _BACKEND_DIR / path
        return path, False

    configured_data_dir = os.environ.get("AGENTJUDGE_DATA_DIR", "").strip()
    data_dir = Path(configured_data_dir).expanduser() if configured_data_dir else _BACKEND_DIR / "data"
    if not data_dir.is_absolute():
        data_dir = _BACKEND_DIR / data_dir
    return data_dir / "secrets" / "audit.hmac.key", True


def _percentile(sorted_vals: list, q: float) -> int | None:
    """Ordered-list percentile (nearest-rank). Returns None for empty list."""
    if not sorted_vals:
        return None
    idx = max(0, min(len(sorted_vals) - 1, round(q * (len(sorted_vals) - 1))))
    return int(sorted_vals[idx])


def _timestamp_or_none(value: object) -> datetime | None:
    """Parse audit protocol timestamps without rejecting legacy opaque values."""
    try:
        parsed = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed


class AuditStore:
    """PostgreSQL-backed audit store — async analogue of the SQLite AuditStore."""

    def __init__(self):
        self._hmac_key = b""
        self._anchor_file: Path | None = None
        # The runtime is deliberately single-owner today.  This lock also
        # preserves commit/anchor order for concurrent sessions in one process.
        self._anchor_lock = asyncio.Lock()
        self._integrity_lock = asyncio.Lock()
        self._integrity_task: asyncio.Task | None = None
        self._last_full_integrity: dict = {
            "ok": False,
            "total": 0,
            "verified": 0,
            "brokenAt": None,
            "reason": "full audit integrity verification has not run",
            "checkMode": "full",
            "lastFullVerifiedAt": None,
        }
        self._expected_latest_anchor: tuple | None = None

    @property
    def external_anchor_configured(self) -> bool:
        """Whether whole-database deletion is independently detectable."""
        return self._anchor_file is not None

    @asynccontextmanager
    async def _anchor_guard(self):
        if self._anchor_file is None:
            yield
            return
        async with self._anchor_lock:
            yield

    @asynccontextmanager
    async def _shared_anchor_guard(self):
        """Serialize anchor verification/mutation across processes.

        The in-process lock is acquired first everywhere.  A PostgreSQL
        session advisory lock then coordinates replicas that share the anchor
        volume, without depending on local filesystem locking semantics.
        """
        async with self._anchor_guard():
            pool = await get_pool()
            async with pool.acquire() as coordination:
                await coordination.execute(
                    "SELECT pg_advisory_lock(hashtextextended($1, 0))",
                    _ANCHOR_ADVISORY_KEY,
                )
                try:
                    yield
                finally:
                    await coordination.execute(
                        "SELECT pg_advisory_unlock(hashtextextended($1, 0))",
                        _ANCHOR_ADVISORY_KEY,
                    )

    # ── Key management ──────────────────────────────────────────────────────

    def _load_key(self) -> bytes:
        """Load the externally managed key or create a local development key."""
        env = os.environ.get("AGENTJUDGE_AUDIT_HMAC_KEY") or os.environ.get("SUPERVISION_AUDIT_HMAC_KEY")
        if env:
            return env.encode("utf-8")

        keyfile, may_create = _audit_key_file()
        if keyfile.exists():
            return keyfile.read_bytes()
        if not may_create:
            raise RuntimeError(f"audit HMAC key file does not exist: {keyfile}")

        key = secrets.token_bytes(32)
        keyfile.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            fd = os.open(keyfile, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            return keyfile.read_bytes()
        with os.fdopen(fd, "wb") as stream:
            stream.write(key)
        return key

    def _row_hmac(self, prev: str, values: tuple) -> str:
        """Compute HMAC-SHA256 of ``prev | row_values``, where *prev* is the
        previous HMAC from the same session."""
        parts: list[str] = []
        for v in values:
            if v is None:
                parts.append("")
            elif isinstance(v, float):
                # REAL (float32) column preserved as float → round to 6 places
                # so the DB-stored value and the Python float agree.
                parts.append(f"{v:.6f}")
            else:
                parts.append(str(v))
        msg = prev + "|".join(parts)
        return hmac.new(self._hmac_key, msg.encode("utf-8"), hashlib.sha256).hexdigest()

    @staticmethod
    def _hmac_values(source, version: int) -> tuple:
        if version >= 3:
            columns = _TOOL_COLS_V3
        elif version >= 2:
            columns = _TOOL_COLS_V2
        else:
            columns = _TOOL_COLS_V1
        values = []
        for column in columns:
            value = source.get(column)
            if column in ("rule_versions", "agent_trace"):
                if isinstance(value, str):
                    try:
                        value = json.loads(value)
                    except json.JSONDecodeError:
                        pass
                if isinstance(value, (list, dict)):
                    value = json.dumps(value, ensure_ascii=False, sort_keys=True,
                                       separators=(",", ":"))
            values.append(value)
        return tuple(values)

    @staticmethod
    def _load_jsonb(value):
        """asyncpg 可能把 jsonb 返回为字符串,统一解析为 list。"""
        if isinstance(value, str):
            try:
                return json.loads(value)
            except json.JSONDecodeError:
                return []
        return value if isinstance(value, list) else []

    # ── Tip anchor helpers (per-session, in DB) ─────────────────────────────

    async def _load_session_tip(self, conn: asyncpg.Connection, session_id: str):
        """Return (count, tip) for a session's audit_tip row, or None."""
        row = await conn.fetchrow(Q.Q_AUDIT_TIP_SELECT, session_id)
        if row is None:
            return None
        mac = hmac.new(
            self._hmac_key,
            f"{row['count']}|{row['tip']}".encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        if mac != row["mac"]:
            return ("__invalid__", None)
        return (int(row["count"]), str(row["tip"]))

    async def _write_session_tip(self, conn: asyncpg.Connection, session_id: str,
                                  count: int, tip: str) -> None:
        """Upsert a per-session audit tip anchor with signed mac."""
        if not self._hmac_key:
            return
        mac = hmac.new(
            self._hmac_key,
            f"{count}|{tip}".encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        await conn.execute(Q.Q_AUDIT_TIP_UPSERT, session_id, count, tip, mac)

    # ── External anchors ───────────────────────────────────────────────────

    async def _append_anchor(self, payload: dict) -> None:
        if self._anchor_file is None:
            raise RuntimeError("external audit anchor is not configured")
        # This write is small, fsynced, and already serialized. Keeping it in
        # the event-loop thread also avoids thread/filesystem incompatibilities
        # in hardened container runtimes.
        external_anchor.append(self._anchor_file, self._hmac_key, payload)
        self._expected_latest_anchor = self._anchor_signature(payload)

    @staticmethod
    def _anchor_signature(event: dict | None) -> tuple | None:
        if event is None:
            return None
        return (
            str(event.get("type") or ""),
            str(event.get("session_id") or ""),
            int(event.get("count", -1)),
            str(event.get("tip") or ""),
        )

    def _read_external_anchors(self) -> tuple[dict[str, dict], str | None]:
        """Return the latest signed external event per session.

        The file intentionally contains no tool arguments, reasons, users or
        other audit content.  It only proves the most recently committed chain
        tip (or an explicitly authorized retention tombstone).
        """
        return external_anchor.read(self._anchor_file, self._hmac_key)

    # ── Lifecycle ───────────────────────────────────────────────────────────

    async def init(self) -> None:
        """Load integrity material after schema migrations have completed."""
        await require_tables("sessions", "tool_calls", "audit_tips")
        self._hmac_key = self._load_key()
        configured_anchor = os.environ.get("AGENTJUDGE_AUDIT_ANCHOR_FILE", "").strip()
        if not configured_anchor:
            raise RuntimeError(
                "external audit anchor is required: set AGENTJUDGE_AUDIT_ANCHOR_FILE"
            )
        anchor = Path(configured_anchor).expanduser()
        if not anchor.is_absolute():
            raise RuntimeError("AGENTJUDGE_AUDIT_ANCHOR_FILE must be an absolute path")
        external_anchor.prepare(anchor)
        self._anchor_file = anchor
        _, anchor_error = self._read_external_anchors()
        if anchor_error:
            raise RuntimeError(anchor_error)

    async def close(self) -> None:
        """Stop integrity monitoring; the PostgreSQL pool is managed globally."""
        task, self._integrity_task = self._integrity_task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    def start_integrity_monitor(self, interval_seconds: float | None = None) -> None:
        """Schedule low-frequency full verification after startup verification."""
        if self._integrity_task is not None:
            return
        configured = interval_seconds
        if configured is None:
            configured = float(os.environ.get(
                "AGENTJUDGE_AUDIT_VERIFY_INTERVAL_SECONDS", "300",
            ))
        interval = max(30.0, float(configured))

        async def monitor() -> None:
            while True:
                await asyncio.sleep(interval)
                try:
                    result = await self.verify_integrity()
                    if not result.get("ok"):
                        _log.error(
                            "background audit integrity verification failed: %s",
                            result.get("reason") or "unknown failure",
                        )
                except asyncio.CancelledError:
                    raise
                except Exception:
                    _log.exception("background audit integrity verification crashed")

        self._integrity_task = asyncio.create_task(
            monitor(), name="agentjudge-audit-full-integrity",
        )

    # ── Writes ──────────────────────────────────────────────────────────────

    async def note_session(self, session_id: str, host_id: str = "",
                            host_name: str = "", agent_id: str = "",
                            system_prompt: str | None = None, ts: str = "") -> None:
        """Upsert a session row. Sets started_at once; bumps ended_at each time.

        ``system_prompt`` / ``agent_id`` are only overwritten when a non-empty
        value is supplied (they often arrive later, on the first llm_input event)."""
        if not session_id:
            return
        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                Q.Q_SESSION_UPSERT,
                session_id, host_id, host_name, agent_id, system_prompt or "", ts, ts,
            )

    async def _get_next_session_seq(self, conn: asyncpg.Connection, session_id: str) -> int:
        """Return the next sequence number for a session (1-based)."""
        row = await conn.fetchrow(Q.Q_NEXT_SESSION_SEQ, session_id)
        return row["nxt"]

    async def _get_last_session_hmac(self, conn: asyncpg.Connection, session_id: str) -> str:
        """Return the most recent HMAC for a session, or empty string if none."""
        row = await conn.fetchrow(Q.Q_LAST_SESSION_HMAC, session_id)
        return row["hmac"] if row and row["hmac"] else ""

    async def record(self, rec: dict) -> None:
        """Atomically append one supervised tool-call and its signed chain tip."""
        session_id = rec.get("session_id", "")
        if not session_id:
            raise ValueError("audit record requires session_id")

        pool = await get_pool()
        async with self._anchor_guard():
            async with pool.acquire() as conn:
                async with conn.transaction():
                    # All writers sharing the external anchor must publish in
                    # the same order as their database commits, across replicas.
                    await conn.execute(
                        "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
                        _ANCHOR_ADVISORY_KEY,
                    )
                    # Serialize writers for one session. Without this lock concurrent
                    # tool calls can choose the same sequence and fork the HMAC chain.
                    await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", session_id)
                    await conn.execute(
                        Q.Q_SESSION_UPSERT,
                        session_id, rec.get("host_id", ""), rec.get("host_name", ""),
                        rec.get("agent_id", ""), "", rec.get("ts", ""), rec.get("ts", ""),
                    )
                    session_seq = await self._get_next_session_seq(conn, session_id)
                    prev_hmac = await self._get_last_session_hmac(conn, session_id)
                    hmac_version = 3
                    # Hash the exact values that will be persisted. Several
                    # columns are defaulted by the insert, so normalize them first.
                    hmac_source = dict(rec)
                    hmac_source.setdefault("tool_call_id", "")
                    hmac_source.setdefault("group_id", "")
                    hmac_source.setdefault("config_version", "")
                    hmac_source.setdefault("rule_versions", [])
                    hmac_source.setdefault("review_priority", "")
                    hmac_source.setdefault("agent_trace", [])
                    values = self._hmac_values(hmac_source, hmac_version)
                    h = self._row_hmac(prev_hmac, values)

                    await conn.execute(
                        Q.Q_TOOL_CALL_INSERT,
                        session_id, session_seq,
                        rec.get("host_id"), rec.get("host_name"), rec.get("ts"),
                        rec.get("tool_name"), rec.get("args"), rec.get("rule_hit"),
                        rec.get("watcher_decision"), rec.get("severity"), rec.get("confidence"),
                        rec.get("watcher_reason"), rec.get("watcher_reasoning"),
                        rec.get("final_action"), rec.get("final_reason"), rec.get("decided_by"),
                        rec.get("tool_call_id", ""), rec.get("session_source"),
                        rec.get("gate_latency_ms"), rec.get("group_id", ""),
                        rec.get("config_version", ""),
                        json.dumps(rec.get("rule_versions") or [], ensure_ascii=False),
                        rec.get("review_priority", ""),
                        json.dumps(rec.get("agent_trace") or [], ensure_ascii=False),
                        h,
                        hmac_version,
                        _timestamp_or_none(rec.get("ts")),
                    )

                    count = await conn.fetchval(Q.Q_TOOL_CALL_COUNT_BY_SESSION, session_id)
                    await self._write_session_tip(conn, session_id, count, h)
                    # The external append is part of the audit success boundary:
                    # an unavailable anchor rolls the database transaction back.
                    # A rare later DB commit failure leaves a detectable phantom
                    # anchor instead of an unaudited or falsely audited allow.
                    await self._append_anchor({
                        "v": 1, "type": "tip", "ts": datetime.now(timezone.utc).isoformat(),
                        "session_id": session_id, "count": int(count), "tip": h,
                    })

    async def note_delivery(
        self, host_id: str, tool_call_id: str, decision_id: str, action: str,
        status: str, reason: str = "",
    ) -> None:
        """Append a transport acknowledgement fact for a terminal decision."""
        if not host_id or not tool_call_id:
            return
        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO decision_deliveries "
                "(host_id, tool_call_id, decision_id, action, status, reason, ts) "
                "VALUES ($1,$2,$3,$4,$5,$6,$7)",
                host_id, tool_call_id, decision_id, action, status, reason[:500],
                datetime.now(timezone.utc),
            )

    async def note_approval_review(
        self, host_id: str, tool_call_id: str, reviewer: str,
        stage: str, reason: str = "",
    ) -> None:
        """Persist one human review before the terminal decision is recorded."""
        if not host_id or not tool_call_id or not reviewer:
            raise ValueError("approval review requires host, call and reviewer")
        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO approval_reviews "
                "(host_id,tool_call_id,reviewer,stage,reason) VALUES ($1,$2,$3,$4,$5)",
                host_id, tool_call_id, reviewer[:128], stage[:32], reason[:500],
            )

    async def approval_reviews(self, host_id: str, tool_call_id: str) -> list[dict]:
        pool = await get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT reviewer,stage,reason,ts FROM approval_reviews "
                "WHERE host_id=$1 AND tool_call_id=$2 ORDER BY id",
                host_id, tool_call_id,
            )
        return [
            {
                **dict(row),
                "ts": row["ts"].isoformat() if row["ts"] else "",
            }
            for row in rows
        ]

    async def note_alert(self, session_id: str = "", host_id: str = "",
                          host_name: str = "", source: str = "", kind: str = "",
                          detail: str = "", ts: str = "") -> None:
        """Record a non-blocking security alert (e.g. indirect-injection detected
        in relayed content the dashboard cannot gate)."""
        if not session_id:
            return
        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                Q.Q_ALERT_INSERT,
                ts, session_id, host_id, host_name, source, kind, (detail or "")[:500],
            )

    async def note_notification(self, tool_call_id: str, channel: str,
                                status: str, error: str = "",
                                attempt: int = 1) -> None:
        """Record one notification attempt (delivery trail for approvals)."""
        if not tool_call_id:
            return
        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO notification_attempts "
                "(tool_call_id, channel, status, error, attempt) "
                "VALUES ($1,$2,$3,$4,$5)",
                tool_call_id, channel, status, (error or "")[:400], int(attempt),
            )

    async def notification_attempts(self, tool_call_id: str) -> list[dict]:
        pool = await get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT id,channel,status,error,attempt,created_at "
                "FROM notification_attempts WHERE tool_call_id=$1 ORDER BY id",
                tool_call_id,
            )
        out = []
        for row in rows:
            item = dict(row)
            item["created_at"] = item["created_at"].isoformat()
            out.append(item)
        return out

    async def note_watcher_diagnostic(self, entry: dict) -> None:
        """Persist one watcher diagnostic entry for long-term accuracy analysis."""
        pool = await get_pool()
        await pool.execute(
            "INSERT INTO watcher_diagnostics "
            "(session_id, tool_name, model, attempted_models, latency_ms, "
            " outcome, degradation, decision, severity, confidence, signals, "
            " reason, error, sent) "
            "VALUES ($1,$2,$3,$4::jsonb,$5,$6,$7,$8,$9,$10,$11::jsonb,$12,$13,$14::jsonb)",
            str(entry.get("session_id") or "")[:128],
            str(entry.get("tool_name") or "")[:128],
            str(entry.get("model") or "")[:128],
            json.dumps(entry.get("attempted_models") or [], ensure_ascii=False),
            entry.get("latency_ms"),
            str(entry.get("outcome") or "")[:64],
            str(entry.get("degradation") or "")[:64],
            str(entry.get("decision") or "")[:16],
            str(entry.get("severity") or "")[:16],
            entry.get("confidence"),
            json.dumps(entry.get("signals") or [], ensure_ascii=False),
            str(entry.get("reason") or "")[:2000],
            str(entry.get("error") or "")[:1000],
            json.dumps(entry.get("sent") or {}, ensure_ascii=False, default=str),
        )

    async def watcher_diagnostics_summary(self) -> dict:
        """Low-cardinality metrics over persisted watcher diagnostics."""
        pool = await get_pool()
        async with pool.acquire() as conn:
            total = await conn.fetchval("SELECT COUNT(*) FROM watcher_diagnostics")
            by_outcome = dict(await conn.fetch(
                "SELECT outcome, COUNT(*) FROM watcher_diagnostics GROUP BY outcome"
            ))
            by_degradation = dict(await conn.fetch(
                "SELECT degradation, COUNT(*) FROM watcher_diagnostics "
                "GROUP BY degradation"
            ))
            by_decision = dict(await conn.fetch(
                "SELECT decision, COUNT(*) FROM watcher_diagnostics "
                "GROUP BY decision"
            ))
            avg_latency = await conn.fetchval(
                "SELECT AVG(latency_ms) FROM watcher_diagnostics "
                "WHERE latency_ms IS NOT NULL"
            )
        return {
            "total": int(total or 0),
            "byOutcome": {str(k): int(v) for k, v in by_outcome.items()},
            "byDegradation": {str(k): int(v) for k, v in by_degradation.items()},
            "byDecision": {str(k): int(v) for k, v in by_decision.items()},
            "avgLatencyMs": round(float(avg_latency or 0), 1),
        }

    async def note_model_run(self, session_id: str, host_id: str = "",
                              run_id: str = "", ts: str = "", phase: str = "start",
                              intent: str = "", group_id: str = "",
                              provider: str = "", model: str = "",
                              principal: str = "", outcome: str = "",
                              duration_ms: int | None = None) -> None:
        """Record a model invocation (llm_input) → trace model_run event, marking
        run/turn boundaries and intent."""
        if not session_id:
            return
        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                Q.Q_MODEL_RUN_INSERT,
                session_id, host_id, group_id, run_id, ts, phase, (intent or "")[:200],
                provider, model, principal, outcome, duration_ms,
                _timestamp_or_none(ts),
            )

    async def note_dataflow_edge(self, session_id: str, host_id: str,
                                  payload: dict, ts: str = "",
                                  reliable: bool = True) -> None:
        """Persist a dataflow edge (``payload`` = ``DataflowEdge.to_payload()``)
        → trace dataflow_edge event.

        ``reliable`` = whether the session assignment is reliable (from
        ``SessionResolver``), used for feedback-loop confidence thresholds.
        """
        if not session_id:
            return
        src = payload.get("source_event", {}) or {}
        snk = payload.get("sink_event", {}) or {}
        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                Q.Q_DATAFLOW_EDGE_INSERT,
                session_id, host_id, ts,
                src.get("tool_call_id", ""), src.get("kind", ""), src.get("detail", ""),
                snk.get("tool_call_id", ""), snk.get("kind", ""), snk.get("detail", ""),
                payload.get("source_skill", ""), payload.get("sink_skill", ""),
                1 if payload.get("cross_skill") else 0,
                payload.get("rule", ""), payload.get("op", ""), payload.get("action", ""),
                payload.get("severity", ""), payload.get("evidence_level", "call_provenance"),
                1 if reliable else 0,
            )

    async def dataflow_edges_rows(self, host_id: str | None = None) -> list[dict]:
        """All dataflow edge rows (for feedback-loop skill aggregation)."""
        pool = await get_pool()
        async with pool.acquire() as conn:
            if host_id:
                rows = await conn.fetch(Q.Q_DATAFLOW_EDGES_BY_HOST, host_id)
            else:
                rows = await conn.fetch(Q.Q_DATAFLOW_EDGES_ALL)
        return [dict(r) for r in rows]

    # ── Trace ───────────────────────────────────────────────────────────────

    async def trace(self, session_id: str) -> dict:
        """Assemble a session's event types into a replayable timeline, sorted
        by (ts, kind priority, row id): model_run ← model_runs; tool_call ←
        tool_calls; decision ← tool_calls (one per row, follows its tool_call);
        delivery ← decision_deliveries; dataflow_edge ← dataflow_edges.
        """
        pool = await get_pool()
        async with pool.acquire() as conn:
            runs = await conn.fetch(Q.Q_MODEL_RUNS_BY_SESSION, session_id)
            calls = await conn.fetch(Q.Q_TOOL_CALLS_BY_SESSION, session_id)
            edges = await conn.fetch(Q.Q_DATAFLOW_EDGES_BY_SESSION, session_id)
            deliveries = await conn.fetch(Q.Q_DELIVERIES_BY_SESSION, session_id)

        events: list[dict] = []
        for r in runs:
            events.append({"ts": r["ts"] or "", "kind": "model_run", "_id": r["id"],
                           "payload": {"run_id": r["run_id"], "phase": r["phase"],
                                       "intent": r["intent"]}})
        for c in calls:
            tcid = c["tool_call_id"] or ""
            events.append({"ts": c["ts"] or "", "kind": "tool_call", "_id": c["id"],
                           "payload": {"tool": c["tool_name"],
                                       "args_preview": (c["args"] or "")[:200],
                                       "tool_call_id": tcid}})
            events.append({"ts": c["ts"] or "", "kind": "decision", "_id": c["id"],
                           "payload": {"decision": c["final_action"],
                                       "decided_by": c["decided_by"],
                                       "severity": c["severity"],
                                       "reason": c["final_reason"],
                                       "rule_hit": c["rule_hit"],
                                       "review_priority": c["review_priority"] or "",
                                       "agent_trace": self._load_jsonb(c["agent_trace"]),
                                       "tool_call_id": tcid}})
        for e in edges:
            events.append({"ts": e["ts"] or "", "kind": "dataflow_edge", "_id": e["id"],
                           "payload": {
                               "source_event": {"tool_call_id": e["source_tool_call_id"],
                                                "kind": e["source_kind"],
                                                "detail": e["source_detail"]},
                               "sink_event": {"tool_call_id": e["sink_tool_call_id"],
                                              "kind": e["sink_kind"],
                                              "detail": e["sink_detail"]},
                               "source_skill": e["source_skill"],
                               "sink_skill": e["sink_skill"],
                               "cross_skill": bool(e["cross_skill"]),
                               "rule": e["rule"], "op": e["op"],
                               "action": e["action"], "severity": e["severity"],
                               "evidence_level": e["evidence_level"]}})
        for d in deliveries:
            events.append({"ts": d["ts"].isoformat(), "kind": "delivery", "_id": d["id"],
                           "payload": {"tool_call_id": d["tool_call_id"],
                                       "decision_id": d["decision_id"],
                                       "action": d["action"], "status": d["status"],
                                       "reason": d["reason"]}})
        events.sort(key=lambda ev: (ev["ts"], _KIND_ORDER.get(ev["kind"], 9), ev["_id"]))
        out = [{"seq": i, "kind": ev["kind"], "ts": ev["ts"], "payload": ev["payload"]}
               for i, ev in enumerate(events, 1)]
        return {"session_id": session_id, "trace": out}

    async def recent_tool_events(
        self, since, limit: int = 500, *, connection=None,
        before: tuple[datetime, int] | None = None,
        until: datetime | None = None,
    ) -> list[dict]:
        """Return persisted, resolved tool approvals for runtime history replay."""
        if connection is not None:
            rows = await connection.fetch(
                Q.Q_RECENT_TOOL_EVENTS, since, max(1, min(limit, 5000)),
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
                Q.Q_RECENT_MODEL_EVENTS, since, max(1, min(limit, 5000)),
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

    # ── Eval / KPI ──────────────────────────────────────────────────────────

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
        """Latest corpus regression scores, or None."""
        pool = await get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(Q.Q_LATEST_EVAL)
        return dict(row) if row else None

    async def eval_online(self, host_id: str | None = None) -> dict:
        """Online 'unlabeled' observability: gate preempt rate, session mapping
        success rate, gate latency percentiles, call count."""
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
                mapped_ok = await conn.fetchval(Q.Q_TOOL_CALLS_MAPPED_OK_BY_HOST, list(_RELIABLE_SOURCES), host_id)
                lat_rows = await conn.fetch(Q.Q_GATE_LATENCY_BY_HOST, gates, host_id)
            else:
                auto = await conn.fetchval(Q.Q_TOOL_CALLS_COUNT_BY_DECIDED, autos)
                preempt = await conn.fetchval(Q.Q_TOOL_CALLS_COUNT_BY_DECIDED, gates)
                mapped_total = await conn.fetchval(Q.Q_TOOL_CALLS_MAPPED_TOTAL)
                mapped_ok = await conn.fetchval(Q.Q_TOOL_CALLS_MAPPED_OK, list(_RELIABLE_SOURCES))
                lat_rows = await conn.fetch(Q.Q_GATE_LATENCY, gates)

        lats = sorted(r["gate_latency_ms"] for r in lat_rows)
        return {
            "n_calls": n_calls,
            "gate_preempt_rate": round(preempt / auto, 4) if auto else 0.0,
            "session_map_success_rate": round(mapped_ok / mapped_total, 4) if mapped_total else 0.0,
            "gate_latency_p50_ms": _percentile(lats, 0.5),
            "gate_latency_p95_ms": _percentile(lats, 0.95),
        }

    # ── Reads ───────────────────────────────────────────────────────────────

    async def alerts(self, limit: int = 100, host_id: str | None = None) -> list[dict]:
        """Recent non-blocking alerts (newest first)."""
        pool = await get_pool()
        async with pool.acquire() as conn:
            if host_id:
                rows = await conn.fetch(Q.Q_ALERTS_BY_HOST, host_id, limit)
            else:
                rows = await conn.fetch(Q.Q_ALERTS_ALL, limit)
        return [dict(r) for r in rows]


    async def verify_integrity(self) -> dict:
        """Run and cache an authoritative full-chain verification."""
        async with self._integrity_lock:
            async with self._shared_anchor_guard():
                result = await self._verify_integrity(require_external=True)
                latest, latest_error = external_anchor.read_latest(
                    self._anchor_file, self._hmac_key,
                )
                if latest_error and result.get("ok"):
                    result = {
                        **result, "ok": False, "reason": latest_error,
                    }
                checked_at = datetime.now(timezone.utc).isoformat()
                result = {
                    **result,
                    "checkMode": "full",
                    "lastFullVerifiedAt": checked_at,
                }
                self._last_full_integrity = dict(result)
                if result.get("ok"):
                    self._expected_latest_anchor = self._anchor_signature(latest)
                return dict(result)

    def cached_integrity(self) -> dict:
        """Return the last full result without touching audit history."""
        return dict(self._last_full_integrity)

    async def verify_readiness(self) -> dict:
        """Bounded readiness check over the latest DB tip and anchor tail.

        Startup/background full scans remain authoritative. During an audit
        commit, the shared coordination lock is busy and readiness returns the
        last full result instead of observing a half-committed DB/file pair.
        """
        cached = self.cached_integrity()
        if not cached.get("ok"):
            return cached
        pool = await get_pool()
        async with pool.acquire() as conn:
            acquired = await conn.fetchval(
                "SELECT pg_try_advisory_lock(hashtextextended($1, 0))",
                _ANCHOR_ADVISORY_KEY,
            )
            if not acquired:
                return {
                    **cached,
                    "checkMode": "cached-during-audit-write",
                }
            try:
                latest, error = external_anchor.read_latest(
                    self._anchor_file, self._hmac_key,
                )
                if error:
                    return {
                        **cached, "ok": False, "reason": error,
                        "checkMode": "lightweight",
                    }
                signature = self._anchor_signature(latest)
                if signature != self._expected_latest_anchor:
                    return {
                        **cached,
                        "ok": False,
                        "reason": "external anchor latest event changed since full verification",
                        "checkMode": "lightweight",
                    }
                if latest is None:
                    tip_count = int(await conn.fetchval(
                        "SELECT COUNT(*) FROM audit_tips",
                    ) or 0)
                    if tip_count:
                        return {
                            **cached, "ok": False,
                            "reason": "database audit tips exist without an external anchor",
                            "checkMode": "lightweight",
                        }
                elif latest["type"] == "retention_tombstone":
                    exists = bool(await conn.fetchval(
                        "SELECT EXISTS(SELECT 1 FROM sessions WHERE session_id=$1)",
                        latest["session_id"],
                    ))
                    if exists:
                        return {
                            **cached, "ok": False,
                            "reason": "latest retention tombstone refers to a live session",
                            "checkMode": "lightweight",
                        }
                else:
                    tip = await conn.fetchrow(Q.Q_AUDIT_TIP_SELECT, latest["session_id"])
                    if tip is None:
                        return {
                            **cached, "ok": False,
                            "reason": "latest external anchor has no database audit tip",
                            "checkMode": "lightweight",
                        }
                    expected_mac = hmac.new(
                        self._hmac_key,
                        f"{tip['count']}|{tip['tip']}".encode("utf-8"),
                        hashlib.sha256,
                    ).hexdigest()
                    if (
                        not hmac.compare_digest(str(tip["mac"]), expected_mac)
                        or int(tip["count"]) != int(latest["count"])
                        or str(tip["tip"] or "") != str(latest.get("tip") or "")
                    ):
                        return {
                            **cached, "ok": False,
                            "reason": "latest database audit tip does not match its anchor",
                            "checkMode": "lightweight",
                        }
                return {
                    **cached,
                    "checkMode": "lightweight",
                    "lightweightCheckedAt": datetime.now(timezone.utc).isoformat(),
                }
            finally:
                await conn.execute(
                    "SELECT pg_advisory_unlock(hashtextextended($1, 0))",
                    _ANCHOR_ADVISORY_KEY,
                )

    async def _verify_integrity(self, *, require_external: bool) -> dict:
        """Recompute per-session HMAC chains to detect tampering.

        Each session maintains its own chain. Rows with ``hmac IS NULL`` are
        treated as a legacy prefix within each session and skipped. The tip
        anchors in ``audit_tips`` are also verified for each session."""
        if require_external:
            external, external_error = self._read_external_anchors()
            if external_error:
                return {"ok": False, "total": 0, "verified": 0, "brokenAt": None,
                        "reason": external_error}
        else:
            external = {}

        pool = await get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(Q.Q_TOOL_CALLS_ALL_ORDERED_FOR_VERIFY)
            db_sessions = set(await conn.fetch(
                "SELECT session_id FROM sessions"
            ))
        db_session_ids = {row["session_id"] for row in db_sessions}

        if not rows:
            undeleted = [
                sid for sid, event in external.items()
                if event["type"] in {"tip", "adopted_tip"} or sid in db_session_ids
            ]
            if undeleted:
                return {"ok": False, "total": 0, "verified": 0, "brokenAt": None,
                        "reason": "externally anchored audit sessions are missing from the database"}
            return {"ok": True, "total": 0, "verified": 0, "brokenAt": None}

        # Group rows by session_id for per-session verification
        total = len(rows)
        verified = 0
        row_idx = 0
        session_state: dict[str, dict] = {}  # session_id -> {count, last_hmac}

        i = 0
        while i < len(rows):
            r = rows[i]
            sid = r["session_id"]
            stored = r["hmac"]
            seq = r["session_seq"]

            if sid not in session_state:
                session_state[sid] = {"count": 0, "last_hmac": "", "started": False,
                                      "prev_hmac": ""}

            state = session_state[sid]

            if stored is None and not state["started"]:
                # Legacy prefix within this session — skip
                state["count"] += 1
                i += 1
                row_idx += 1
                continue

            state["started"] = True
            hmac_version = int(r.get("hmac_version") or 1)
            values = self._hmac_values(r, hmac_version)
            expected = self._row_hmac(state["prev_hmac"], values)

            if expected != stored:
                return {"ok": False, "total": total, "verified": verified,
                        "brokenAt": row_idx + 1,
                        "reason": f"HMAC mismatch at session {sid!r}, seq {seq}"}

            verified += 1
            state["prev_hmac"] = stored
            state["last_hmac"] = stored or ""
            state["count"] += 1
            i += 1
            row_idx += 1

        # If there are rows but none verifiable (all HMAC wiped)
        if rows and verified == 0:
            return {"ok": False, "total": total, "verified": 0, "brokenAt": 1,
                    "reason": "no verifiable rows — HMAC chains wiped"}

        # Verify per-session tip anchors
        pool2 = await get_pool()
        async with pool2.acquire() as conn:
            tips = await conn.fetch(Q.Q_AUDIT_TIPS_ALL)

        tip_map = {t["session_id"]: t for t in tips}

        for sid, state in session_state.items():
            if state["count"] == 0:
                continue
            tip_row = tip_map.get(sid)
            if tip_row is None:
                return {"ok": False, "total": total, "verified": verified,
                        "brokenAt": total,
                        "reason": f"audit tip anchor missing for session {sid!r}"}
            mac = hmac.new(
                self._hmac_key,
                f"{tip_row['count']}|{tip_row['tip']}".encode("utf-8"),
                hashlib.sha256,
            ).hexdigest()
            if mac != tip_row["mac"]:
                return {"ok": False, "total": total, "verified": verified,
                        "brokenAt": total,
                        "reason": f"audit tip anchor tampered for session {sid!r}"}
            if state["count"] != tip_row["count"] or state["last_hmac"] != (tip_row["tip"] or ""):
                return {"ok": False, "total": total, "verified": verified,
                        "brokenAt": total,
                        "reason": f"tail truncated/tampered — anchor mismatch for session {sid!r}"}

        # A configured external file closes the same-database deletion gap.
        # Every live chain must have an exact external tip, while a retention
        # tombstone is only valid when that session really is absent.
        if require_external and self._anchor_file is not None:
            for sid, state in session_state.items():
                if state["count"] == 0:
                    continue
                event = external.get(sid)
                if event is None:
                    return {"ok": False, "total": total, "verified": verified,
                            "brokenAt": total,
                            "reason": f"external anchor missing for session {sid!r}"}
                if event["type"] not in {"tip", "adopted_tip"}:
                    return {"ok": False, "total": total, "verified": verified,
                            "brokenAt": total,
                            "reason": f"live session {sid!r} has a retention tombstone"}
                if int(event.get("count", -1)) != state["count"] \
                        or str(event.get("tip", "")) != state["last_hmac"]:
                    return {"ok": False, "total": total, "verified": verified,
                            "brokenAt": total,
                            "reason": f"external anchor mismatch for session {sid!r}"}
            for sid, event in external.items():
                if event["type"] in {"tip", "adopted_tip"} and sid not in session_state:
                    return {"ok": False, "total": total, "verified": verified,
                            "brokenAt": total,
                            "reason": f"externally anchored session {sid!r} was deleted"}
                if event["type"] == "retention_tombstone" and sid in db_session_ids:
                    return {"ok": False, "total": total, "verified": verified,
                            "brokenAt": total,
                            "reason": f"retention tombstone for live session {sid!r}"}

        return {"ok": True, "total": total, "verified": verified, "brokenAt": None}

    async def adopt_unanchored_history(self, actor: str) -> dict:
        """Explicitly anchor verified chains that predate external anchoring."""
        from .adoption import adopt_unanchored_history
        return await adopt_unanchored_history(self, actor)

    async def retention_status(self, days: int) -> dict:
        """Count sessions eligible for an explicit retention run."""
        days = max(1, min(3650, int(days)))
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        timestamp_expr = "COALESCE(NULLIF(ended_at,''), NULLIF(started_at,''))"
        query = f"""
            SELECT COUNT(*) FROM sessions
            WHERE {timestamp_expr} ~ '^\\d{{4}}-\\d{{2}}-\\d{{2}}T'
              AND {timestamp_expr}::timestamptz < $1
        """
        pool = await get_pool()
        async with pool.acquire() as conn:
            count = await conn.fetchval(query, cutoff)
        return {
            "days": days, "cutoff": cutoff.isoformat(), "eligibleSessions": int(count or 0),
            "externalAnchorConfigured": self._anchor_file is not None,
        }

    async def purge_before(self, cutoff: datetime, actor: str, limit: int = 1000) -> dict:
        """Delete old sessions only after writing signed external tombstones."""
        if self._anchor_file is None:
            raise RuntimeError("retention requires AGENTJUDGE_AUDIT_ANCHOR_FILE")
        if cutoff.tzinfo is None:
            raise ValueError("retention cutoff must be timezone-aware")
        limit = max(1, min(1000, int(limit)))
        timestamp_expr = "COALESCE(NULLIF(ended_at,''), NULLIF(started_at,''))"
        select_query = f"""
            SELECT session_id FROM sessions
            WHERE {timestamp_expr} ~ '^\\d{{4}}-\\d{{2}}-\\d{{2}}T'
              AND {timestamp_expr}::timestamptz < $1
            ORDER BY {timestamp_expr}::timestamptz ASC LIMIT $2
            FOR UPDATE
        """
        purged: list[str] = []
        pool = await get_pool()
        async with self._anchor_guard():
            async with pool.acquire() as conn, conn.transaction():
                await conn.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
                    _ANCHOR_ADVISORY_KEY,
                )
                sessions = await conn.fetch(select_query, cutoff, limit)
                for row in sessions:
                    sid = row["session_id"]
                    tip = await conn.fetchrow(Q.Q_AUDIT_TIP_SELECT, sid)
                    if tip is None:
                        # Session metadata without a signed tool chain can be
                        # deleted, but still receives an explicit tombstone.
                        count, chain_tip = 0, ""
                    else:
                        loaded = await self._load_session_tip(conn, sid)
                        if loaded is None or loaded[0] == "__invalid__":
                            raise RuntimeError(f"cannot retain session with invalid audit tip: {sid}")
                        count, chain_tip = loaded
                    await self._append_anchor({
                        "v": 1, "type": "retention_tombstone",
                        "ts": datetime.now(timezone.utc).isoformat(),
                        "session_id": sid, "count": int(count), "tip": chain_tip,
                        "actor": (actor or "unknown")[:128],
                    })
                    # Delete protocol records tied to this session's exact calls.
                    call_match = (
                        "EXISTS (SELECT 1 FROM tool_calls t WHERE t.session_id=$1 "
                        "AND t.host_id={table}.host_id AND t.tool_call_id={table}.tool_call_id)"
                    )
                    for table in ("approval_state_changes", "approval_reviews",
                                  "decision_deliveries", "approval_states"):
                        await conn.execute(
                            f"DELETE FROM {table} WHERE " + call_match.format(table=table), sid,
                        )
                    await conn.execute(
                        "DELETE FROM notification_attempts n WHERE EXISTS "
                        "(SELECT 1 FROM tool_calls t WHERE t.session_id=$1 "
                        "AND t.tool_call_id=n.tool_call_id)", sid,
                    )
                    for table in ("model_runs", "dataflow_edges", "alerts", "tool_calls",
                                  "audit_tips", "sessions"):
                        await conn.execute(f"DELETE FROM {table} WHERE session_id=$1", sid)
                    purged.append(sid)
        return {"purgedSessions": len(purged), "sessionIds": purged, "limit": limit}

    async def rule_hits(self, host_id: str | None = None) -> list[dict]:
        """Per-rule hit counts (busiest first)."""
        pool = await get_pool()
        async with pool.acquire() as conn:
            if host_id:
                rows = await conn.fetch(Q.Q_RULE_HITS_BY_HOST, host_id)
            else:
                rows = await conn.fetch(Q.Q_RULE_HITS)
        return [dict(r) for r in rows]

    async def timeseries(self, buckets: int = 24, host_id: str | None = None) -> list[dict]:
        """Hourly decision buckets (oldest→newest)."""
        pool = await get_pool()
        async with pool.acquire() as conn:
            if host_id:
                rows = await conn.fetch(Q.Q_TIMESERIES_BY_HOST, host_id, buckets)
            else:
                rows = await conn.fetch(Q.Q_TIMESERIES, buckets)
        return [dict(r) for r in reversed(rows)]

    async def sessions(self, limit: int = 100, host_id: str | None = None) -> list[dict]:
        """Session list (newest first) with per-session decision counts."""
        pool = await get_pool()
        async with pool.acquire() as conn:
            if host_id:
                rows = await conn.fetch(Q.Q_SESSIONS_BY_HOST, host_id, limit)
            else:
                rows = await conn.fetch(Q.Q_SESSIONS, limit)
        return [dict(r) for r in rows]

    async def sessions_since(
        self, since: datetime, limit: int = 300, host_id: str | None = None,
    ) -> list[dict]:
        """Return sessions whose last timestamp falls inside the requested range."""
        pool = await get_pool()
        timestamp_expr = "COALESCE(NULLIF(s.ended_at,''), NULLIF(s.started_at,''))"
        valid_timestamp = f"{timestamp_expr} ~ '^\\d{{4}}-\\d{{2}}-\\d{{2}}T'"
        args: list = [since, max(1, min(2000, int(limit)))]
        host_clause = ""
        if host_id:
            host_clause = "AND s.host_id=$3"
            args.append(host_id)
        query = f"""
            SELECT s.*,
              (SELECT COUNT(*) FROM tool_calls t WHERE t.session_id=s.session_id) AS tool_total,
              (SELECT COUNT(*) FROM tool_calls t WHERE t.session_id=s.session_id AND t.final_action='deny') AS denied,
              (SELECT COUNT(*) FROM tool_calls t WHERE t.session_id=s.session_id AND t.final_action='allow') AS allowed
            FROM sessions s
            WHERE {valid_timestamp}
              AND {timestamp_expr}::timestamptz >= $1 {host_clause}
            ORDER BY s.ended_at DESC, s.started_at DESC LIMIT $2
        """
        async with pool.acquire() as conn:
            rows = await conn.fetch(query, *args)
        return [dict(row) for row in rows]

    async def session_detail(self, session_id: str) -> dict | None:
        """A session plus its ordered tool-call timeline.

        The session summary carries the same decision counts as the list
        projection, so the detail page and the list page read one shape.
        """
        pool = await get_pool()
        async with pool.acquire() as conn:
            srow = await conn.fetchrow(Q.Q_SESSION_BY_ID, session_id)
            if srow is None:
                return None
            calls = [dict(c) for c in await conn.fetch(
                Q.Q_TOOL_CALLS_BY_SESSION, session_id,
            )]
        session = dict(srow)
        session["tool_total"] = len(calls)
        session["denied"] = sum(1 for c in calls if c.get("final_action") == "deny")
        session["allowed"] = sum(1 for c in calls if c.get("final_action") == "allow")
        session["escalated"] = sum(
            1 for c in calls
            if str(c.get("decided_by") or "") not in _AUTOMATED_DECIDERS_SET
        )
        return {"session": session, "calls": calls}

    async def recent_blocks(self, limit: int = 50, host_id: str | None = None) -> list[dict]:
        """Most recently blocked/escalated tool calls (newest first)."""
        limit = max(1, min(500, limit))
        pool = await get_pool()
        async with pool.acquire() as conn:
            if host_id:
                rows = await conn.fetch(Q.Q_RECENT_BLOCKS_BY_HOST, host_id, limit)
            else:
                rows = await conn.fetch(Q.Q_RECENT_BLOCKS, limit)
        return [dict(r) for r in rows]

    async def stats(self, host_id: str | None = None) -> dict:
        """Aggregate metrics for the cluster dashboard."""
        empty = {
            "total": 0, "allowed": 0, "denied": 0, "escalated": 0,
            "interceptionRate": 0.0, "sessions": 0,
            "bySeverity": {}, "byDecidedBy": {}, "byHost": [],
        }
        pool = await get_pool()
        async with pool.acquire() as conn:
            if host_id:
                total = await conn.fetchval(Q.Q_TOOL_CALLS_COUNT_BY_HOST, host_id)
                allowed = await conn.fetchval(Q.Q_STATS_ALLOWED_BY_HOST, host_id)
                denied = await conn.fetchval(Q.Q_STATS_DENIED_BY_HOST, host_id)
                escalated = await conn.fetchval(Q.Q_STATS_ESCALATED_BY_HOST, host_id)
                sessions_count = await conn.fetchval(Q.Q_SESSIONS_COUNT_BY_HOST, host_id)
                sev = await conn.fetch(Q.Q_STATS_SEVERITY_BY_HOST, host_id)
                by = await conn.fetch(Q.Q_STATS_DECIDED_BY_BY_HOST, host_id)
                hosts = await conn.fetch(Q.Q_STATS_BY_HOST_FILTERED, host_id)
            else:
                total = await conn.fetchval(Q.Q_TOOL_CALLS_COUNT)
                allowed = await conn.fetchval(Q.Q_STATS_ALLOWED)
                denied = await conn.fetchval(Q.Q_STATS_DENIED)
                escalated = await conn.fetchval(Q.Q_STATS_ESCALATED)
                sessions_count = await conn.fetchval(Q.Q_SESSIONS_COUNT)
                sev = await conn.fetch(Q.Q_STATS_SEVERITY)
                by = await conn.fetch(Q.Q_STATS_DECIDED_BY)
                hosts = await conn.fetch(Q.Q_STATS_BY_HOST)

        return {
            "total": total,
            "allowed": allowed,
            "denied": denied,
            "escalated": escalated,
            "interceptionRate": round(denied / total, 4) if total else 0.0,
            "sessions": sessions_count,
            "bySeverity": {r["k"]: r["c"] for r in sev},
            "byDecidedBy": {r["k"]: r["c"] for r in by},
            "byHost": [dict(r) for r in hosts],
        }
