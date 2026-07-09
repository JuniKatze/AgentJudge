from ..log import get_logger
_log = get_logger(__name__)
"""SQLite-backed audit log + statistics.

One small single-file database (``data/audit.db``). Two tables:

- ``sessions``   — identity + metadata per agent session (system prompt, host…)
- ``tool_calls`` — one row per supervised tool call with its full decision chain

All methods are synchronous; callers on the asyncio loop should invoke them via
``asyncio.to_thread`` so the event loop never blocks on disk I/O. A single
connection (``check_same_thread=False``) is guarded by a threading lock, which is
ample for the dashboard's volume and keeps writes serialised + consistent.
"""

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    session_id    TEXT PRIMARY KEY,
    host_id       TEXT,
    host_name     TEXT,
    agent_id      TEXT,
    system_prompt TEXT,
    started_at    TEXT,
    ended_at      TEXT
);
CREATE TABLE IF NOT EXISTS tool_calls (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id       TEXT,
    host_id          TEXT,
    host_name        TEXT,
    ts               TEXT,
    tool_name        TEXT,
    args             TEXT,
    rule_hit         TEXT,
    watcher_decision TEXT,
    severity         TEXT,
    confidence       REAL,
    watcher_reason   TEXT,
    watcher_reasoning TEXT,
    final_action     TEXT,
    final_reason     TEXT,
    decided_by       TEXT,
    tool_call_id     TEXT,
    session_source   TEXT,
    gate_latency_ms  INTEGER,
    hmac             TEXT
);
CREATE INDEX IF NOT EXISTS idx_tool_calls_session ON tool_calls(session_id);
CREATE INDEX IF NOT EXISTS idx_tool_calls_id ON tool_calls(id);

-- 会话 trace 的两类「非 tool_call」事件持久化(方案 §6/§7):
--   model_runs:    每条 llm_input 一行(标 run/turn 边界 + 意图),→ model_run 事件
--   dataflow_edges: 数据流规则命中一行(跨步 source→sink 连线 + 归因),→ dataflow_edge 事件
-- tool_call + decision 两类事件复用 tool_calls 表(已按 session 存、有序、带决策链)。
CREATE TABLE IF NOT EXISTS model_runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  TEXT,
    host_id     TEXT,
    run_id      TEXT,
    ts          TEXT,
    phase       TEXT,
    intent      TEXT
);
CREATE INDEX IF NOT EXISTS idx_model_runs_session ON model_runs(session_id);

CREATE TABLE IF NOT EXISTS dataflow_edges (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id          TEXT,
    host_id             TEXT,
    ts                  TEXT,
    source_tool_call_id TEXT,
    source_kind         TEXT,
    source_detail       TEXT,
    sink_tool_call_id   TEXT,
    sink_kind           TEXT,
    sink_detail         TEXT,
    source_skill        TEXT,
    sink_skill          TEXT,
    cross_skill         INTEGER,
    rule                TEXT,
    op                  TEXT,
    action              TEXT,
    severity            TEXT,
    evidence_level      TEXT,
    reliable            INTEGER
);
CREATE INDEX IF NOT EXISTS idx_dataflow_edges_session ON dataflow_edges(session_id);

-- Non-blocking alerts (e.g. hidden-ASCII indirect-injection detected in relayed
-- llm_input/llm_output content the dashboard observes but cannot gate).
CREATE TABLE IF NOT EXISTS alerts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          TEXT,
    session_id  TEXT,
    host_id     TEXT,
    host_name   TEXT,
    source      TEXT,
    kind        TEXT,
    detail      TEXT
);
CREATE INDEX IF NOT EXISTS idx_alerts_session ON alerts(session_id);

-- 评估语料回归快照(方案 §4 左栏「有标签」分):每跑一次语料写一行,固化版本与样本量。
CREATE TABLE IF NOT EXISTS eval_runs (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    corpus_version TEXT,
    recall         REAL,
    fpr            REAL,
    n_positive     INTEGER,
    n_negative     INTEGER,
    ran_at         TEXT
);
"""

# 确定性门(在 watcher/LLM 之前了结)——门抢先率分子 + 延迟分位只统计这些行(不含 LLM)。
_DETERMINISTIC_GATES = ("rules", "scanner", "honeytoken", "contract", "dataflow")
# 可靠的会话来源(映射成功率分子)。
_RELIABLE_SOURCES = ("plugin", "run_map")


def _percentile(sorted_vals: list, q: float) -> int | None:
    """有序列表的 q 分位(最近秩法);空列表返回 None。"""
    if not sorted_vals:
        return None
    idx = max(0, min(len(sorted_vals) - 1, round(q * (len(sorted_vals) - 1))))
    return int(sorted_vals[idx])

_TOOL_COLS = (
    "session_id", "host_id", "host_name", "ts", "tool_name", "args",
    "rule_hit", "watcher_decision", "severity", "confidence", "watcher_reason",
    "watcher_reasoning", "final_action", "final_reason", "decided_by",
)


class AuditStore:
    def __init__(self, path: Path):
        self._path = path
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None
        self._hmac_key = b""
        self._last_hmac = ""
        # 防截断锚点:链长 + 尾 hmac,用 key 再 HMAC 一次写到 DB 外的 sidecar。
        # 攻击者删尾行/清空 hmac 后,没有 key 就无法伪造匹配的锚点 → 校验必失败。
        self._tip_path = path.parent / "audit.tip"
        self._row_count = 0

    def _load_key(self) -> bytes:
        """Tamper-evidence key: from env if set (preferred), else a persisted
        per-install random key under data/ (gitignored). Stable across restarts."""
        env = os.environ.get("AGENTJUDGE_AUDIT_HMAC_KEY") or os.environ.get("SUPERVISION_AUDIT_HMAC_KEY")
        if env:
            return env.encode("utf-8")
        keyfile = self._path.parent / "audit.hmac.key"
        if keyfile.exists():
            return keyfile.read_bytes()
        key = secrets.token_bytes(32)
        keyfile.write_bytes(key)
        return key

    def _row_hmac(self, prev: str, values: tuple) -> str:
        msg = prev + "|".join("" if v is None else str(v) for v in values)
        return hmac.new(self._hmac_key, msg.encode("utf-8"), hashlib.sha256).hexdigest()

    # ── Lifecycle ──
    def init(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self._path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(_SCHEMA)
            # Migrate older DBs: add columns introduced after first release.
            existing = {r[1] for r in self._conn.execute("PRAGMA table_info(tool_calls)").fetchall()}
            if "watcher_reasoning" not in existing:
                self._conn.execute("ALTER TABLE tool_calls ADD COLUMN watcher_reasoning TEXT")
            if "tool_call_id" not in existing:
                self._conn.execute("ALTER TABLE tool_calls ADD COLUMN tool_call_id TEXT")
            if "session_source" not in existing:
                self._conn.execute("ALTER TABLE tool_calls ADD COLUMN session_source TEXT")
            if "gate_latency_ms" not in existing:
                self._conn.execute("ALTER TABLE tool_calls ADD COLUMN gate_latency_ms INTEGER")
            edge_cols = {r[1] for r in self._conn.execute("PRAGMA table_info(dataflow_edges)").fetchall()}
            if edge_cols and "reliable" not in edge_cols:   # 反哺三档门槛要用边的会话置信
                self._conn.execute("ALTER TABLE dataflow_edges ADD COLUMN reliable INTEGER")
            if "hmac" not in existing:
                self._conn.execute("ALTER TABLE tool_calls ADD COLUMN hmac TEXT")
            self._conn.commit()
            self._hmac_key = self._load_key()
            row = self._conn.execute(
                "SELECT hmac FROM tool_calls WHERE hmac IS NOT NULL ORDER BY id DESC LIMIT 1"
            ).fetchone()
            self._last_hmac = row["hmac"] if row and row["hmac"] else ""
            self._row_count = self._conn.execute("SELECT COUNT(*) FROM tool_calls").fetchone()[0]

    # ── 防截断锚点(sidecar,用 key 签名) ──
    def _write_tip(self) -> None:
        if not self._hmac_key:
            return
        try:
            tip = self._last_hmac or ""
            mac = hmac.new(self._hmac_key, f"{self._row_count}|{tip}".encode("utf-8"),
                           hashlib.sha256).hexdigest()
            self._tip_path.write_text(
                json.dumps({"count": self._row_count, "tip": tip, "mac": mac}), encoding="utf-8")
        except Exception as e:
            _log.info(f" audit tip write failed: {e!r}")

    def _read_tip(self):
        """返回 (count, tip);无 sidecar → None;mac 不匹配(锚点被篡改)→ ('__invalid__', None)。"""
        try:
            if not self._tip_path.exists():
                return None
            d = json.loads(self._tip_path.read_text(encoding="utf-8"))
            mac = hmac.new(self._hmac_key, f"{d['count']}|{d['tip']}".encode("utf-8"),
                           hashlib.sha256).hexdigest()
            if mac != d.get("mac"):
                return ("__invalid__", None)
            return (int(d["count"]), str(d["tip"]))
        except Exception:
            return None

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    # ── Writes ──
    def note_session(self, session_id: str, host_id: str = "", host_name: str = "",
                     agent_id: str = "", system_prompt: str | None = None, ts: str = "") -> None:
        """Upsert a session row. Sets started_at once; bumps ended_at each time.

        ``system_prompt``/``agent_id`` are only overwritten when a non-empty value
        is supplied (they often arrive later, on the first llm_input event)."""
        if not session_id or self._conn is None:
            return
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO sessions (session_id, host_id, host_name, agent_id, system_prompt, started_at, ended_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    host_id       = excluded.host_id,
                    host_name     = excluded.host_name,
                    agent_id      = COALESCE(NULLIF(excluded.agent_id, ''), sessions.agent_id),
                    system_prompt = COALESCE(NULLIF(excluded.system_prompt, ''), sessions.system_prompt),
                    ended_at      = excluded.ended_at
                """,
                (session_id, host_id, host_name, agent_id, system_prompt or "", ts, ts),
            )
            self._conn.commit()

    def record(self, rec: dict) -> None:
        """Insert one supervised tool-call row. ``rec`` keys mirror _TOOL_COLS."""
        if self._conn is None:
            return
        # Ensure a parent session row exists / refresh its ended_at. Done first
        # because note_session takes the same (non-reentrant) lock.
        self.note_session(
            rec.get("session_id", ""), rec.get("host_id", ""), rec.get("host_name", ""),
            rec.get("agent_id", ""), None, rec.get("ts", ""),
        )
        with self._lock:
            cols = ", ".join(_TOOL_COLS)
            ph = ", ".join("?" for _ in _TOOL_COLS)
            values = tuple(rec.get(c) for c in _TOOL_COLS)
            h = self._row_hmac(self._last_hmac, values)  # chain into a tamper-evident log
            # tool_call_id(trace 锚点)、session_source / gate_latency_ms(后补观测元数据)
            # 均不进 HMAC——它们不参与原始裁决证据链,既有链不破(方案 §2)。
            self._conn.execute(
                f"INSERT INTO tool_calls ({cols}, tool_call_id, session_source, gate_latency_ms, hmac) "
                f"VALUES ({ph}, ?, ?, ?, ?)",
                values + (rec.get("tool_call_id", ""), rec.get("session_source"),
                          rec.get("gate_latency_ms"), h),
            )
            self._conn.commit()
            self._last_hmac = h
            self._row_count += 1
            self._write_tip()   # 更新防截断锚点

    def note_alert(self, session_id: str = "", host_id: str = "", host_name: str = "",
                   source: str = "", kind: str = "", detail: str = "", ts: str = "") -> None:
        """Record a non-blocking security alert (e.g. indirect-injection detected
        in relayed content the dashboard cannot gate)."""
        if self._conn is None:
            return
        with self._lock:
            self._conn.execute(
                "INSERT INTO alerts (ts, session_id, host_id, host_name, source, kind, detail) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (ts, session_id, host_id, host_name, source, kind, (detail or "")[:500]),
            )
            self._conn.commit()

    def note_model_run(self, session_id: str, host_id: str = "", run_id: str = "",
                       ts: str = "", phase: str = "start", intent: str = "") -> None:
        """记录一次模型唤起(llm_input)→ trace 的 model_run 事件,标 run/turn 边界 + 意图。"""
        if not session_id or self._conn is None:
            return
        with self._lock:
            self._conn.execute(
                "INSERT INTO model_runs (session_id, host_id, run_id, ts, phase, intent) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (session_id, host_id, run_id, ts, phase, (intent or "")[:200]),
            )
            self._conn.commit()

    def note_dataflow_edge(self, session_id: str, host_id: str, payload: dict,
                           ts: str = "", reliable: bool = True) -> None:
        """持久化一条数据流边(payload = DataflowEdge.to_payload())→ trace 的 dataflow_edge 事件。

        ``reliable`` = 该会话归属是否可信(来自 SessionResolver),供反哺三档门槛判置信。
        """
        if not session_id or self._conn is None:
            return
        src = payload.get("source_event", {}) or {}
        snk = payload.get("sink_event", {}) or {}
        with self._lock:
            self._conn.execute(
                "INSERT INTO dataflow_edges (session_id, host_id, ts, source_tool_call_id, "
                "source_kind, source_detail, sink_tool_call_id, sink_kind, sink_detail, "
                "source_skill, sink_skill, cross_skill, rule, op, action, severity, evidence_level, reliable) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (session_id, host_id, ts,
                 src.get("tool_call_id", ""), src.get("kind", ""), src.get("detail", ""),
                 snk.get("tool_call_id", ""), snk.get("kind", ""), snk.get("detail", ""),
                 payload.get("source_skill", ""), payload.get("sink_skill", ""),
                 1 if payload.get("cross_skill") else 0,
                 payload.get("rule", ""), payload.get("op", ""), payload.get("action", ""),
                 payload.get("severity", ""), payload.get("evidence_level", "call_provenance"),
                 1 if reliable else 0),
            )
            self._conn.commit()

    def dataflow_edges_rows(self, host_id: str | None = None) -> list[dict]:
        """所有数据流边行(供闭环反哺按 skill 聚合);newest 无所谓,反哺自分组。"""
        if self._conn is None:
            return []
        where, p = ("WHERE host_id = ?", (host_id,)) if host_id else ("", ())
        with self._lock:
            rows = self._conn.execute(
                f"SELECT id, session_id, source_skill, sink_skill, cross_skill, rule, "
                f"severity, reliable FROM dataflow_edges {where} ORDER BY id ASC", p
            ).fetchall()
        return [dict(r) for r in rows]

    # 4 类事件的时序排序键:同一时刻 model_run < tool_call < decision < dataflow_edge。
    _KIND_ORDER = {"model_run": 0, "tool_call": 1, "decision": 2, "dataflow_edge": 3}

    def trace(self, session_id: str) -> dict:
        """把一条会话的 4 类事件按时序装配成可回放的时间轴(方案 §7)。

        - model_run   ← model_runs 表
        - tool_call   ← tool_calls 表(每行一条)
        - decision    ← tool_calls 表(每行一条,紧跟其 tool_call)
        - dataflow_edge ← dataflow_edges 表
        按 (ts, kind 优先级, 行 id) 排序;ts 为插件时间戳(ms 级),保证跨表时序正确。
        """
        if self._conn is None:
            return {"session_id": session_id, "trace": []}
        with self._lock:
            runs = self._conn.execute(
                "SELECT * FROM model_runs WHERE session_id = ? ORDER BY id ASC", (session_id,)).fetchall()
            calls = self._conn.execute(
                "SELECT * FROM tool_calls WHERE session_id = ? ORDER BY id ASC", (session_id,)).fetchall()
            edges = self._conn.execute(
                "SELECT * FROM dataflow_edges WHERE session_id = ? ORDER BY id ASC", (session_id,)).fetchall()
        events: list[dict] = []
        for r in runs:
            events.append({"ts": r["ts"] or "", "kind": "model_run", "_id": r["id"],
                           "payload": {"run_id": r["run_id"], "phase": r["phase"], "intent": r["intent"]}})
        for c in calls:
            tcid = c["tool_call_id"] or ""
            events.append({"ts": c["ts"] or "", "kind": "tool_call", "_id": c["id"],
                           "payload": {"tool": c["tool_name"], "args_preview": (c["args"] or "")[:200],
                                       "tool_call_id": tcid}})
            events.append({"ts": c["ts"] or "", "kind": "decision", "_id": c["id"],
                           "payload": {"decision": c["final_action"], "decided_by": c["decided_by"],
                                       "severity": c["severity"], "reason": c["final_reason"],
                                       "rule_hit": c["rule_hit"], "tool_call_id": tcid}})
        for e in edges:
            events.append({"ts": e["ts"] or "", "kind": "dataflow_edge", "_id": e["id"],
                           "payload": {
                               "source_event": {"tool_call_id": e["source_tool_call_id"],
                                                "kind": e["source_kind"], "detail": e["source_detail"]},
                               "sink_event": {"tool_call_id": e["sink_tool_call_id"],
                                              "kind": e["sink_kind"], "detail": e["sink_detail"]},
                               "source_skill": e["source_skill"], "sink_skill": e["sink_skill"],
                               "cross_skill": bool(e["cross_skill"]), "rule": e["rule"], "op": e["op"],
                               "action": e["action"], "severity": e["severity"],
                               "evidence_level": e["evidence_level"]}})
        events.sort(key=lambda ev: (ev["ts"], self._KIND_ORDER.get(ev["kind"], 9), ev["_id"]))
        out = [{"seq": i, "kind": ev["kind"], "ts": ev["ts"], "payload": ev["payload"]}
               for i, ev in enumerate(events, 1)]
        return {"session_id": session_id, "trace": out}

    # ── 评估 / KPI(方案 §4) ──────────────────────────────────────────────────
    def note_eval_run(self, corpus_version: str, recall: float, fpr: float,
                      n_positive: int, n_negative: int, ran_at: str = "") -> None:
        """写一行语料回归快照(由离线 `python -m app.eval.runtime_corpus` 调用,不在线上实时算)。"""
        if self._conn is None:
            return
        with self._lock:
            self._conn.execute(
                "INSERT INTO eval_runs (corpus_version, recall, fpr, n_positive, n_negative, ran_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (corpus_version, recall, fpr, n_positive, n_negative, ran_at),
            )
            self._conn.commit()

    def latest_eval(self) -> dict | None:
        """最新一版语料回归分(左栏「有标签」),无则 None。"""
        if self._conn is None:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT corpus_version, recall, fpr, n_positive, n_negative, ran_at "
                "FROM eval_runs ORDER BY id DESC LIMIT 1"
            ).fetchone()
        return dict(row) if row else None

    def eval_online(self, host_id: str | None = None) -> dict:
        """线上「无标签」观测分:门抢先率 / 映射成功率 / 门链延迟分位 / 样本量。"""
        empty = {"n_calls": 0, "gate_preempt_rate": 0.0, "session_map_success_rate": 0.0,
                 "gate_latency_p50_ms": None, "gate_latency_p95_ms": None}
        if self._conn is None:
            return empty
        where, p = ("WHERE host_id = ?", (host_id,)) if host_id else ("", ())
        gates = _DETERMINISTIC_GATES
        autos = gates + ("watcher", "policy")
        ph_gates = ",".join("?" for _ in gates)
        ph_autos = ",".join("?" for _ in autos)
        ph_reliable = ",".join("?" for _ in _RELIABLE_SOURCES)
        with self._lock:
            n_calls = self._conn.execute(f"SELECT COUNT(*) FROM tool_calls {where}", p).fetchone()[0]
            if not n_calls:
                return empty
            auto = self._conn.execute(
                f"SELECT COUNT(*) FROM tool_calls WHERE decided_by IN ({ph_autos})"
                + (" AND host_id = ?" if host_id else ""), autos + (p if host_id else ())
            ).fetchone()[0]
            preempt = self._conn.execute(
                f"SELECT COUNT(*) FROM tool_calls WHERE decided_by IN ({ph_gates})"
                + (" AND host_id = ?" if host_id else ""), gates + (p if host_id else ())
            ).fetchone()[0]
            mapped_total = self._conn.execute(
                f"SELECT COUNT(*) FROM tool_calls WHERE session_source IS NOT NULL AND session_source != ''"
                + (" AND host_id = ?" if host_id else ""), p if host_id else ()
            ).fetchone()[0]
            mapped_ok = self._conn.execute(
                f"SELECT COUNT(*) FROM tool_calls WHERE session_source IN ({ph_reliable})"
                + (" AND host_id = ?" if host_id else ""), _RELIABLE_SOURCES + (p if host_id else ())
            ).fetchone()[0]
            lat_rows = self._conn.execute(
                f"SELECT gate_latency_ms FROM tool_calls WHERE gate_latency_ms IS NOT NULL "
                f"AND decided_by IN ({ph_gates})" + (" AND host_id = ?" if host_id else ""),
                gates + (p if host_id else ())
            ).fetchall()
        lats = sorted(r[0] for r in lat_rows)
        return {
            "n_calls": n_calls,
            "gate_preempt_rate": round(preempt / auto, 4) if auto else 0.0,
            "session_map_success_rate": round(mapped_ok / mapped_total, 4) if mapped_total else 0.0,
            "gate_latency_p50_ms": _percentile(lats, 0.5),
            "gate_latency_p95_ms": _percentile(lats, 0.95),
        }

    # ── Reads ──
    def alerts(self, limit: int = 100, host_id: str | None = None) -> list[dict]:
        """Recent non-blocking alerts (newest first)."""
        if self._conn is None:
            return []
        where, params = ("WHERE host_id = ?", (host_id,)) if host_id else ("", ())
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM alerts {where} ORDER BY id DESC LIMIT ?", params + (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def verify_integrity(self) -> dict:
        """Recompute the HMAC chain to detect tampering. Legacy rows written
        before HMAC existed (hmac IS NULL) form an unverified prefix that is
        skipped; the verifiable chain starts at the first hmac'd row."""
        if self._conn is None:
            return {"ok": True, "total": 0, "verified": 0, "brokenAt": None}
        with self._lock:
            rows = self._conn.execute(
                f"SELECT {', '.join(_TOOL_COLS)}, hmac, id FROM tool_calls ORDER BY id ASC"
            ).fetchall()
        prev = ""
        started = False
        verified = 0
        for i, r in enumerate(rows):
            stored = r["hmac"]
            if stored is None and not started:
                continue  # legacy prefix
            started = True
            values = tuple(r[c] for c in _TOOL_COLS)
            if self._row_hmac(prev, values) != stored:
                return {"ok": False, "total": len(rows), "verified": verified, "brokenAt": i + 1}
            verified += 1
            prev = stored

        # (审计修复 D1)有行却一条都验不了 = 整链 hmac 被清空,不能当"全 legacy"放过。
        if rows and verified == 0:
            return {"ok": False, "total": len(rows), "verified": 0, "brokenAt": 1,
                    "reason": "no verifiable rows — HMAC chain wiped"}

        # (审计修复 D2)对 sidecar 锚点:检测尾部截断 / 锚点被篡改。
        anchor = self._read_tip()
        if anchor is not None:
            exp_count, exp_tip = anchor
            if exp_count == "__invalid__":
                return {"ok": False, "total": len(rows), "verified": verified,
                        "brokenAt": len(rows), "reason": "audit tip anchor tampered"}
            actual_tip = (rows[-1]["hmac"] or "") if rows else ""
            if len(rows) != exp_count or actual_tip != (exp_tip or ""):
                return {"ok": False, "total": len(rows), "verified": verified,
                        "brokenAt": len(rows), "reason": "tail truncated/tampered — anchor mismatch"}

        return {"ok": True, "total": len(rows), "verified": verified, "brokenAt": None}

    def rule_hits(self, host_id: str | None = None) -> list[dict]:
        """Per-rule hit counts (busiest first) — surfaces hot rules + (by absence)
        dead rules that never fire and could be pruned."""
        if self._conn is None:
            return []
        host_filter = "AND host_id = ?" if host_id else ""
        params = (host_id,) if host_id else ()
        with self._lock:
            rows = self._conn.execute(
                "SELECT rule_hit AS rule_id, COUNT(*) AS count FROM tool_calls "
                f"WHERE rule_hit IS NOT NULL AND rule_hit != '' {host_filter} "
                "GROUP BY rule_hit ORDER BY count DESC",
                params,
            ).fetchall()
        return [dict(r) for r in rows]

    def timeseries(self, buckets: int = 24, host_id: str | None = None) -> list[dict]:
        """Hourly decision buckets (oldest→newest): total / denied / by-rules /
        by-watcher. The rising share of rules-vs-watcher is the self-learning curve."""
        if self._conn is None:
            return []
        host_filter = "AND host_id = ?" if host_id else ""
        params = (host_id, buckets) if host_id else (buckets,)
        with self._lock:
            rows = self._conn.execute(
                "SELECT substr(ts,1,13) AS bucket, COUNT(*) AS total, "
                "SUM(CASE WHEN final_action='deny' THEN 1 ELSE 0 END) AS denied, "
                "SUM(CASE WHEN decided_by='rules' THEN 1 ELSE 0 END) AS by_rules, "
                "SUM(CASE WHEN decided_by='watcher' THEN 1 ELSE 0 END) AS by_watcher "
                f"FROM tool_calls WHERE ts != '' {host_filter} GROUP BY bucket ORDER BY bucket DESC LIMIT ?",
                params,
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    def sessions(self, limit: int = 100) -> list[dict]:
        """Session list (newest first) with per-session decision counts."""
        if self._conn is None:
            return []
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT s.*,
                  (SELECT COUNT(*) FROM tool_calls t WHERE t.session_id = s.session_id) AS tool_total,
                  (SELECT COUNT(*) FROM tool_calls t WHERE t.session_id = s.session_id AND t.final_action = 'deny')  AS denied,
                  (SELECT COUNT(*) FROM tool_calls t WHERE t.session_id = s.session_id AND t.final_action = 'allow') AS allowed,
                  (SELECT COUNT(*) FROM tool_calls t WHERE t.session_id = s.session_id AND t.decided_by = 'operator') AS escalated
                FROM sessions s
                ORDER BY s.ended_at DESC, s.started_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def session_detail(self, session_id: str) -> dict | None:
        """A session plus its ordered tool-call timeline."""
        if self._conn is None:
            return None
        with self._lock:
            srow = self._conn.execute(
                "SELECT * FROM sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
            if srow is None:
                return None
            calls = self._conn.execute(
                "SELECT * FROM tool_calls WHERE session_id = ? ORDER BY id ASC", (session_id,)
            ).fetchall()
        return {"session": dict(srow), "calls": [dict(c) for c in calls]}

    def recent_blocks(self, limit: int = 50, host_id: str | None = None) -> list[dict]:
        """最近被拦截/转人工的工具调用(final_action != 'allow'),最新优先。"""
        if self._conn is None:
            return []
        limit = max(1, min(500, limit))
        if host_id:
            where, params = "WHERE final_action != 'allow' AND host_id = ?", (host_id, limit)
        else:
            where, params = "WHERE final_action != 'allow'", (limit,)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT id, ts, tool_name, host_name, decided_by, final_action, "
                f"final_reason, severity, rule_hit, session_id "
                f"FROM tool_calls {where} ORDER BY id DESC LIMIT ?",
                params,
            ).fetchall()
        return [dict(r) for r in rows]

    def stats(self, host_id: str | None = None) -> dict:
        """Aggregate metrics for the cluster dashboard."""
        empty = {
            "total": 0, "allowed": 0, "denied": 0, "escalated": 0,
            "interceptionRate": 0.0, "sessions": 0,
            "bySeverity": {}, "byDecidedBy": {}, "byHost": [],
        }
        if self._conn is None:
            return empty
        where, p = ("WHERE host_id = ?", (host_id,)) if host_id else ("", ())
        and_host = "AND host_id = ?" if host_id else ""
        with self._lock:
            total = self._conn.execute(f"SELECT COUNT(*) FROM tool_calls {where}", p).fetchone()[0]
            allowed = self._conn.execute(
                f"SELECT COUNT(*) FROM tool_calls WHERE final_action='allow' {and_host}", p
            ).fetchone()[0]
            denied = self._conn.execute(
                f"SELECT COUNT(*) FROM tool_calls WHERE final_action='deny' {and_host}", p
            ).fetchone()[0]
            escalated = self._conn.execute(
                f"SELECT COUNT(*) FROM tool_calls WHERE decided_by='operator' {and_host}", p
            ).fetchone()[0]
            # sessions: count distinct sessions that have tool_calls for this host
            if host_id:
                sessions = self._conn.execute(
                    "SELECT COUNT(DISTINCT session_id) FROM tool_calls WHERE host_id = ?", p
                ).fetchone()[0]
            else:
                sessions = self._conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
            sev = self._conn.execute(
                f"SELECT COALESCE(NULLIF(severity,''),'unknown') AS k, COUNT(*) AS c "
                f"FROM tool_calls {where} GROUP BY k",
                p,
            ).fetchall()
            by = self._conn.execute(
                f"SELECT COALESCE(NULLIF(decided_by,''),'unknown') AS k, COUNT(*) AS c "
                f"FROM tool_calls {where} GROUP BY k",
                p,
            ).fetchall()
            hosts = self._conn.execute(
                f"""
                SELECT host_id,
                  COALESCE(NULLIF(host_name,''),'?') AS host_name,
                  COUNT(*) AS total,
                  SUM(CASE WHEN final_action='deny'  THEN 1 ELSE 0 END) AS denied,
                  SUM(CASE WHEN final_action='allow' THEN 1 ELSE 0 END) AS allowed,
                  COUNT(DISTINCT session_id) AS sessions
                FROM tool_calls {where} GROUP BY host_id ORDER BY total DESC
                """,
                p,
            ).fetchall()
        return {
            "total": total,
            "allowed": allowed,
            "denied": denied,
            "escalated": escalated,
            "interceptionRate": round(denied / total, 4) if total else 0.0,
            "sessions": sessions,
            "bySeverity": {r["k"]: r["c"] for r in sev},
            "byDecidedBy": {r["k"]: r["c"] for r in by},
            "byHost": [dict(r) for r in hosts],
        }
