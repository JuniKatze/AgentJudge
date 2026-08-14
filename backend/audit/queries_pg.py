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

# Human decisions store the authenticated administrator username in
# ``decided_by``.  Everything in this closed set is an automated/system source;
# a non-empty value outside the set is therefore a real operator identity.
_AUTOMATED_DECIDERS = (
    "'rules','watcher','policy','scanner','dataflow','dlp','contract','audit',"
    "'pointer_timeout','backend_timeout','approval_window','operator_logout',"
    "'honeytoken','pipeline_error','shadow','unknown'"
)

AUTOMATED_DECIDERS_SET = frozenset(
    name.strip("'") for name in _AUTOMATED_DECIDERS.split(",") if name.strip()
)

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

Q_SESSIONS = f"""
SELECT s.*,
     (SELECT COUNT(*) FROM tool_calls t WHERE t.session_id = s.session_id) AS tool_total,
     (SELECT COUNT(*) FROM tool_calls t WHERE t.session_id = s.session_id AND t.final_action = 'deny')  AS denied,
     (SELECT COUNT(*) FROM tool_calls t WHERE t.session_id = s.session_id AND t.final_action = 'allow') AS allowed,
     (SELECT COUNT(*) FROM tool_calls t WHERE t.session_id = s.session_id
        AND COALESCE(t.decided_by, '') NOT IN ('', {_AUTOMATED_DECIDERS})) AS escalated
FROM sessions s
ORDER BY s.ended_at DESC, s.started_at DESC
LIMIT $1
"""

# 分页 + 服务端筛选的会话查询。tool_total/denied/escalated 是子查询列,
# 因此把 Q_SESSIONS 包成 CTE,外层再按 outcome 过滤 + LIMIT/OFFSET。
# 参数顺序: $1 host_id(空串=不过滤), $2 关键词, $3 outcome, $4 limit, $5 offset
_SESSIONS_CTE = f"""
WITH session_rows AS (
  SELECT s.*,
     (SELECT COUNT(*) FROM tool_calls t WHERE t.session_id = s.session_id) AS tool_total,
     (SELECT COUNT(*) FROM tool_calls t WHERE t.session_id = s.session_id AND t.final_action = 'deny')  AS denied,
     (SELECT COUNT(*) FROM tool_calls t WHERE t.session_id = s.session_id AND t.final_action = 'allow') AS allowed,
     (SELECT COUNT(*) FROM tool_calls t WHERE t.session_id = s.session_id
        AND COALESCE(t.decided_by, '') NOT IN ('', {_AUTOMATED_DECIDERS})) AS escalated
  FROM sessions s
  WHERE ($1::text = '' OR s.host_id = $1)
    AND ($2::text = '' OR s.session_id ILIKE '%' || $2 || '%'
      OR COALESCE(s.host_name, '') ILIKE '%' || $2 || '%'
      OR COALESCE(s.agent_id, '') ILIKE '%' || $2 || '%')
)
"""

# outcome 过滤条件（与服务端筛选保持一致,前端 OutcomeFilter 镜像）。
_SESSIONS_OUTCOME = """
  WHERE $3::text = 'all'
     OR ($3::text = 'blocked' AND denied > 0)
     OR ($3::text = 'manual' AND escalated > 0)
     OR ($3::text = 'allowed' AND tool_total > 0 AND denied = 0)
"""

Q_SESSIONS_PAGE = _SESSIONS_CTE + """
SELECT * FROM session_rows
""" + _SESSIONS_OUTCOME + """
ORDER BY ended_at DESC, started_at DESC
LIMIT $4 OFFSET $5
"""

# 同一筛选条件下的全量计数 + 聚合（顶部统计行,与分页无关）。
Q_SESSIONS_PAGE_SUMMARY = _SESSIONS_CTE + """
SELECT
  COUNT(*) AS total,
  COALESCE(SUM(tool_total), 0) AS calls,
  COALESCE(SUM(denied), 0) AS denied,
  COALESCE(SUM(escalated), 0) AS escalated
FROM session_rows
""" + _SESSIONS_OUTCOME + """
"""

Q_SESSIONS_BY_HOST = f"""
SELECT s.*,
     (SELECT COUNT(*) FROM tool_calls t WHERE t.session_id = s.session_id) AS tool_total,
     (SELECT COUNT(*) FROM tool_calls t WHERE t.session_id = s.session_id AND t.final_action = 'deny')  AS denied,
     (SELECT COUNT(*) FROM tool_calls t WHERE t.session_id = s.session_id AND t.final_action = 'allow') AS allowed,
     (SELECT COUNT(*) FROM tool_calls t WHERE t.session_id = s.session_id
        AND COALESCE(t.decided_by, '') NOT IN ('', {_AUTOMATED_DECIDERS})) AS escalated
FROM sessions s
WHERE s.host_id = $1
ORDER BY s.ended_at DESC, s.started_at DESC
LIMIT $2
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
       decided_by, tool_call_id, session_source, gate_latency_ms,
       group_id, config_version, rule_versions, review_priority,
       agent_trace, hmac, hmac_version, ts_at)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14,
        $15, $16, $17, $18, $19, $20, $21, $22::jsonb, $23,
        $24::jsonb, $25, $26, $27)
"""

Q_TOOL_CALL_COUNT_BY_SESSION = (
    "SELECT COUNT(*) FROM tool_calls WHERE session_id = $1"
)

Q_TOOL_CALLS_BY_SESSION = (
    "SELECT * FROM tool_calls WHERE session_id = $1 ORDER BY id ASC"
)

Q_RECENT_TOOL_EVENTS = """
SELECT t.*, s.agent_id, g.name AS group_name,
       delivery.status AS delivery_status,
       delivery.reason AS delivery_reason
FROM tool_calls t
LEFT JOIN sessions s ON s.session_id = t.session_id
LEFT JOIN agent_groups g ON g.id = t.group_id
LEFT JOIN LATERAL (
    SELECT d.status, d.reason
    FROM decision_deliveries d
    WHERE d.host_id = t.host_id AND d.tool_call_id = t.tool_call_id
    ORDER BY d.id DESC
    LIMIT 1
) delivery ON TRUE
WHERE t.ts_at >= $1::timestamptz
  AND t.ts_at <= $5::timestamptz
  AND ($3::timestamptz IS NULL
       OR t.ts_at < $3::timestamptz
       OR (t.ts_at = $3::timestamptz AND t.id < $4::bigint))
ORDER BY t.ts_at DESC, t.id DESC
LIMIT $2
"""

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

# Columns for both integrity payload versions.
Q_TOOL_CALLS_ALL_ORDERED_FOR_VERIFY = (
    "SELECT session_id, host_id, host_name, ts, tool_name, args, "
    "rule_hit, watcher_decision, severity, confidence, watcher_reason, "
    "watcher_reasoning, final_action, final_reason, decided_by, "
    "tool_call_id, session_source, gate_latency_ms, group_id, config_version, "
    "rule_versions, review_priority, agent_trace, hmac, hmac_version, "
    "id, session_seq "
    "FROM tool_calls ORDER BY session_id ASC, session_seq ASC"
)

Q_DELIVERIES_BY_SESSION = """
SELECT d.*
FROM decision_deliveries d
JOIN tool_calls t
  ON t.host_id = d.host_id AND t.tool_call_id = d.tool_call_id
WHERE t.session_id = $1
ORDER BY d.id ASC
"""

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
    "INSERT INTO model_runs (session_id, host_id, group_id, run_id, ts, phase, intent, "
    "provider, model, principal, outcome, duration_ms, ts_at) "
    "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13)"
)

Q_MODEL_RUNS_BY_SESSION = (
    "SELECT * FROM model_runs WHERE session_id = $1 ORDER BY id ASC"
)

Q_RECENT_MODEL_EVENTS = """
WITH starts AS (
    SELECT DISTINCT ON (m.host_id, m.run_id) m.*
    FROM model_runs m
    WHERE m.phase = 'start'
      AND m.run_id IS NOT NULL AND m.run_id != ''
      AND m.ts_at >= $1::timestamptz
      AND m.ts_at <= $5::timestamptz
      AND ($3::timestamptz IS NULL
           OR m.ts_at < $3::timestamptz
           OR (m.ts_at = $3::timestamptz AND m.id < $4::bigint))
    ORDER BY m.host_id, m.run_id, m.id DESC
)
SELECT starts.*, s.host_name, s.agent_id, g.name AS group_name,
       ended.ts AS ended_at, ended.outcome AS end_outcome,
       ended.duration_ms AS end_duration_ms
FROM starts
LEFT JOIN sessions s ON s.session_id = starts.session_id
LEFT JOIN agent_groups g ON g.id = starts.group_id
LEFT JOIN LATERAL (
    SELECT e.ts, e.outcome, e.duration_ms
    FROM model_runs e
    WHERE e.host_id = starts.host_id AND e.run_id = starts.run_id AND e.phase = 'end'
    ORDER BY e.id DESC
    LIMIT 1
) ended ON TRUE
ORDER BY starts.ts_at DESC, starts.id DESC
LIMIT $2
"""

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

Q_STATS_ESCALATED = f"SELECT COUNT(*) FROM tool_calls WHERE COALESCE(decided_by, '') NOT IN ('', {_AUTOMATED_DECIDERS})"

Q_STATS_ESCALATED_BY_HOST = f"SELECT COUNT(*) FROM tool_calls WHERE COALESCE(decided_by, '') NOT IN ('', {_AUTOMATED_DECIDERS}) AND host_id = $1"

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
