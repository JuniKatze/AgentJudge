"""Raw SQL query templates for the PostgreSQL audit store.

Each constant is a raw SQL string with ``$1``, ``$2``, … positional
parameter placeholders.  They are used as ``conn.fetch(Q_XXX, arg1, arg2)``
— never formatted or interpolated at the call site.
"""

# ── audit_tips ────────────────────────────────────────────────────────────────

Q_AUDIT_TIP_SELECT = "SELECT count, tip, mac FROM audit_tips WHERE session_id = $1"

Q_AUDIT_TIP_UPSERT = """
INSERT INTO audit_tips (session_id, count, tip, mac)
VALUES ($1, $2, $3, $4)
ON CONFLICT (session_id) DO UPDATE SET
    count = EXCLUDED.count,
    tip   = EXCLUDED.tip,
    mac   = EXCLUDED.mac
"""

Q_AUDIT_TIPS_ALL = "SELECT session_id, count, tip, mac FROM audit_tips"

# ── sessions ──────────────────────────────────────────────────────────────────

Q_SESSION_UPSERT = """
INSERT INTO sessions (session_id, host_id, host_name, agent_id,
       system_prompt, started_at, ended_at)
VALUES ($1, $2, $3, $4, $5, $6, $7)
ON CONFLICT (session_id) DO UPDATE SET
    host_id       = EXCLUDED.host_id,
    host_name     = EXCLUDED.host_name,
    agent_id      = COALESCE(NULLIF(EXCLUDED.agent_id, ''), sessions.agent_id),
    system_prompt = COALESCE(NULLIF(EXCLUDED.system_prompt, ''), sessions.system_prompt),
    ended_at      = EXCLUDED.ended_at
"""

Q_SESSION_BY_ID = "SELECT * FROM sessions WHERE session_id = $1"

Q_SESSIONS = """
SELECT s.*,
     (SELECT COUNT(*) FROM tool_calls t WHERE t.session_id = s.session_id) AS tool_total,
     (SELECT COUNT(*) FROM tool_calls t WHERE t.session_id = s.session_id AND t.final_action = 'deny')  AS denied,
     (SELECT COUNT(*) FROM tool_calls t WHERE t.session_id = s.session_id AND t.final_action = 'allow') AS allowed,
     (SELECT COUNT(*) FROM tool_calls t WHERE t.session_id = s.session_id AND t.decided_by = 'operator') AS escalated
FROM sessions s
ORDER BY s.ended_at DESC, s.started_at DESC
LIMIT $1
"""

Q_SESSIONS_COUNT = "SELECT COUNT(*) FROM sessions"

Q_SESSIONS_COUNT_BY_HOST = (
    "SELECT COUNT(DISTINCT session_id) FROM tool_calls WHERE host_id = $1"
)

# ── tool_calls ────────────────────────────────────────────────────────────────

Q_NEXT_SESSION_SEQ = (
    "SELECT COALESCE(MAX(session_seq), 0) + 1 AS nxt "
    "FROM tool_calls WHERE session_id = $1"
)

Q_LAST_SESSION_HMAC = (
    "SELECT hmac FROM tool_calls WHERE session_id = $1 AND hmac IS NOT NULL "
    "ORDER BY session_seq DESC LIMIT 1"
)

Q_TOOL_CALL_INSERT = """
INSERT INTO tool_calls (session_id, session_seq, host_id, host_name, ts,
       tool_name, args, rule_hit, watcher_decision, severity, confidence,
       watcher_reason, watcher_reasoning, final_action, final_reason,
       decided_by, tool_call_id, session_source, gate_latency_ms, hmac)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14,
        $15, $16, $17, $18, $19, $20)
"""

Q_TOOL_CALL_COUNT_BY_SESSION = (
    "SELECT COUNT(*) FROM tool_calls WHERE session_id = $1"
)

Q_TOOL_CALLS_BY_SESSION = (
    "SELECT * FROM tool_calls WHERE session_id = $1 ORDER BY id ASC"
)

Q_TOOL_CALLS_COUNT = "SELECT COUNT(*) FROM tool_calls"

Q_TOOL_CALLS_COUNT_BY_HOST = (
    "SELECT COUNT(*) FROM tool_calls WHERE host_id = $1"
)

Q_TOOL_CALLS_COUNT_BY_DECIDED = (
    "SELECT COUNT(*) FROM tool_calls WHERE decided_by = ANY($1::text[])"
)

Q_TOOL_CALLS_COUNT_BY_DECIDED_AND_HOST = (
    "SELECT COUNT(*) FROM tool_calls "
    "WHERE decided_by = ANY($1::text[]) AND host_id = $2"
)

Q_TOOL_CALLS_MAPPED_TOTAL = (
    "SELECT COUNT(*) FROM tool_calls "
    "WHERE session_source IS NOT NULL AND session_source != ''"
)

Q_TOOL_CALLS_MAPPED_TOTAL_BY_HOST = (
    "SELECT COUNT(*) FROM tool_calls "
    "WHERE session_source IS NOT NULL AND session_source != '' AND host_id = $1"
)

Q_TOOL_CALLS_MAPPED_OK = (
    "SELECT COUNT(*) FROM tool_calls WHERE session_source = ANY($1::text[])"
)

Q_TOOL_CALLS_MAPPED_OK_BY_HOST = (
    "SELECT COUNT(*) FROM tool_calls "
    "WHERE session_source = ANY($1::text[]) AND host_id = $2"
)

Q_GATE_LATENCY = (
    "SELECT gate_latency_ms FROM tool_calls "
    "WHERE gate_latency_ms IS NOT NULL AND decided_by = ANY($1::text[])"
)

Q_GATE_LATENCY_BY_HOST = (
    "SELECT gate_latency_ms FROM tool_calls "
    "WHERE gate_latency_ms IS NOT NULL AND decided_by = ANY($1::text[]) "
    "AND host_id = $2"
)

# Columns for the integrity-verification scan (matches _TOOL_COLS order).
Q_TOOL_CALLS_ALL_ORDERED_FOR_VERIFY = (
    "SELECT session_id, host_id, host_name, ts, tool_name, args, "
    "rule_hit, watcher_decision, severity, confidence, watcher_reason, "
    "watcher_reasoning, final_action, final_reason, decided_by, "
    "hmac, id, session_id, session_seq "
    "FROM tool_calls ORDER BY session_id ASC, session_seq ASC"
)

# ── alerts ────────────────────────────────────────────────────────────────────

Q_ALERT_INSERT = (
    "INSERT INTO alerts (ts, session_id, host_id, host_name, source, kind, detail) "
    "VALUES ($1, $2, $3, $4, $5, $6, $7)"
)

Q_ALERTS_ALL = "SELECT * FROM alerts ORDER BY id DESC LIMIT $1"

Q_ALERTS_BY_HOST = (
    "SELECT * FROM alerts WHERE host_id = $1 ORDER BY id DESC LIMIT $2"
)

# ── model_runs ────────────────────────────────────────────────────────────────

Q_MODEL_RUN_INSERT = (
    "INSERT INTO model_runs (session_id, host_id, run_id, ts, phase, intent) "
    "VALUES ($1, $2, $3, $4, $5, $6)"
)

Q_MODEL_RUNS_BY_SESSION = (
    "SELECT * FROM model_runs WHERE session_id = $1 ORDER BY id ASC"
)

# ── dataflow_edges ────────────────────────────────────────────────────────────

Q_DATAFLOW_EDGE_INSERT = (
    "INSERT INTO dataflow_edges (session_id, host_id, ts, source_tool_call_id, "
    "source_kind, source_detail, sink_tool_call_id, sink_kind, sink_detail, "
    "source_skill, sink_skill, cross_skill, rule, op, action, severity, "
    "evidence_level, reliable) "
    "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, "
    "$14, $15, $16, $17, $18)"
)

Q_DATAFLOW_EDGES_ALL = (
    "SELECT id, session_id, source_skill, sink_skill, cross_skill, "
    "rule, severity, reliable FROM dataflow_edges ORDER BY id ASC"
)

Q_DATAFLOW_EDGES_BY_HOST = (
    "SELECT id, session_id, source_skill, sink_skill, cross_skill, "
    "rule, severity, reliable FROM dataflow_edges "
    "WHERE host_id = $1 ORDER BY id ASC"
)

Q_DATAFLOW_EDGES_BY_SESSION = (
    "SELECT * FROM dataflow_edges WHERE session_id = $1 ORDER BY id ASC"
)

# ── eval_runs ─────────────────────────────────────────────────────────────────

Q_EVAL_RUN_INSERT = (
    "INSERT INTO eval_runs (corpus_version, recall, fpr, n_positive, n_negative, ran_at) "
    "VALUES ($1, $2, $3, $4, $5, $6)"
)

Q_LATEST_EVAL = (
    "SELECT corpus_version, recall, fpr, n_positive, n_negative, ran_at "
    "FROM eval_runs ORDER BY id DESC LIMIT 1"
)

# ── analytical / aggregated reads ─────────────────────────────────────────────

Q_RULE_HITS = (
    "SELECT rule_hit AS rule_id, COUNT(*) AS count FROM tool_calls "
    "WHERE rule_hit IS NOT NULL AND rule_hit != '' "
    "GROUP BY rule_hit ORDER BY count DESC"
)

Q_RULE_HITS_BY_HOST = (
    "SELECT rule_hit AS rule_id, COUNT(*) AS count FROM tool_calls "
    "WHERE rule_hit IS NOT NULL AND rule_hit != '' AND host_id = $1 "
    "GROUP BY rule_hit ORDER BY count DESC"
)

Q_TIMESERIES = (
    "SELECT LEFT(ts, 13) AS bucket, COUNT(*) AS total, "
    "SUM(CASE WHEN final_action = 'deny' THEN 1 ELSE 0 END) AS denied, "
    "SUM(CASE WHEN decided_by = 'rules' THEN 1 ELSE 0 END) AS by_rules, "
    "SUM(CASE WHEN decided_by = 'watcher' THEN 1 ELSE 0 END) AS by_watcher "
    "FROM tool_calls WHERE ts != '' "
    "GROUP BY bucket ORDER BY bucket DESC LIMIT $1"
)

Q_TIMESERIES_BY_HOST = (
    "SELECT LEFT(ts, 13) AS bucket, COUNT(*) AS total, "
    "SUM(CASE WHEN final_action = 'deny' THEN 1 ELSE 0 END) AS denied, "
    "SUM(CASE WHEN decided_by = 'rules' THEN 1 ELSE 0 END) AS by_rules, "
    "SUM(CASE WHEN decided_by = 'watcher' THEN 1 ELSE 0 END) AS by_watcher "
    "FROM tool_calls WHERE ts != '' AND host_id = $1 "
    "GROUP BY bucket ORDER BY bucket DESC LIMIT $2"
)

Q_RECENT_BLOCKS = (
    "SELECT id, ts, tool_name, host_name, decided_by, final_action, "
    "final_reason, severity, rule_hit, session_id "
    "FROM tool_calls WHERE final_action != 'allow' "
    "ORDER BY id DESC LIMIT $1"
)

Q_RECENT_BLOCKS_BY_HOST = (
    "SELECT id, ts, tool_name, host_name, decided_by, final_action, "
    "final_reason, severity, rule_hit, session_id "
    "FROM tool_calls WHERE final_action != 'allow' AND host_id = $1 "
    "ORDER BY id DESC LIMIT $2"
)

# ── stats sub-queries ─────────────────────────────────────────────────────────

Q_STATS_ALLOWED = (
    "SELECT COUNT(*) FROM tool_calls WHERE final_action = 'allow'"
)

Q_STATS_ALLOWED_BY_HOST = (
    "SELECT COUNT(*) FROM tool_calls WHERE final_action = 'allow' AND host_id = $1"
)

Q_STATS_DENIED = (
    "SELECT COUNT(*) FROM tool_calls WHERE final_action = 'deny'"
)

Q_STATS_DENIED_BY_HOST = (
    "SELECT COUNT(*) FROM tool_calls WHERE final_action = 'deny' AND host_id = $1"
)

Q_STATS_ESCALATED = (
    "SELECT COUNT(*) FROM tool_calls WHERE decided_by = 'operator'"
)

Q_STATS_ESCALATED_BY_HOST = (
    "SELECT COUNT(*) FROM tool_calls WHERE decided_by = 'operator' AND host_id = $1"
)

Q_STATS_SEVERITY = (
    "SELECT COALESCE(NULLIF(severity, ''), 'unknown') AS k, COUNT(*) AS c "
    "FROM tool_calls GROUP BY k"
)

Q_STATS_SEVERITY_BY_HOST = (
    "SELECT COALESCE(NULLIF(severity, ''), 'unknown') AS k, COUNT(*) AS c "
    "FROM tool_calls WHERE host_id = $1 GROUP BY k"
)

Q_STATS_DECIDED_BY = (
    "SELECT COALESCE(NULLIF(decided_by, ''), 'unknown') AS k, COUNT(*) AS c "
    "FROM tool_calls GROUP BY k"
)

Q_STATS_DECIDED_BY_BY_HOST = (
    "SELECT COALESCE(NULLIF(decided_by, ''), 'unknown') AS k, COUNT(*) AS c "
    "FROM tool_calls WHERE host_id = $1 GROUP BY k"
)

Q_STATS_BY_HOST = """
SELECT host_id,
     COALESCE(NULLIF(host_name, ''), '?') AS host_name,
     COUNT(*) AS total,
     SUM(CASE WHEN final_action = 'deny'  THEN 1 ELSE 0 END) AS denied,
     SUM(CASE WHEN final_action = 'allow' THEN 1 ELSE 0 END) AS allowed,
     COUNT(DISTINCT session_id) AS sessions
FROM tool_calls
GROUP BY host_id, host_name ORDER BY total DESC
"""

Q_STATS_BY_HOST_FILTERED = """
SELECT host_id,
     COALESCE(NULLIF(host_name, ''), '?') AS host_name,
     COUNT(*) AS total,
     SUM(CASE WHEN final_action = 'deny'  THEN 1 ELSE 0 END) AS denied,
     SUM(CASE WHEN final_action = 'allow' THEN 1 ELSE 0 END) AS allowed,
     COUNT(DISTINCT session_id) AS sessions
FROM tool_calls WHERE host_id = $1
GROUP BY host_id, host_name ORDER BY total DESC
"""
