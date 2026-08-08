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
    id               SERIAL PRIMARY KEY,
    session_id       TEXT NOT NULL,
    session_seq      INTEGER NOT NULL,
    host_id          TEXT,
    host_name        TEXT,
    ts               TEXT,
    tool_name        TEXT,
    args             TEXT,
    rule_hit         TEXT,
    watcher_decision TEXT,
    severity         TEXT,
    confidence       DOUBLE PRECISION,
    watcher_reason   TEXT,
    watcher_reasoning TEXT,
    final_action     TEXT,
    final_reason     TEXT,
    decided_by       TEXT,
    tool_call_id     TEXT,
    session_source   TEXT,
    gate_latency_ms  INTEGER,
    group_id          TEXT,
    config_version    TEXT,
    rule_versions     JSONB NOT NULL DEFAULT '[]'::jsonb,
    review_priority   TEXT NOT NULL DEFAULT '',
    agent_trace       JSONB NOT NULL DEFAULT '[]'::jsonb,
    hmac             TEXT,
    hmac_version     INTEGER NOT NULL DEFAULT 1
);
ALTER TABLE tool_calls ADD COLUMN IF NOT EXISTS group_id TEXT;
ALTER TABLE tool_calls ADD COLUMN IF NOT EXISTS config_version TEXT;
ALTER TABLE tool_calls ADD COLUMN IF NOT EXISTS rule_versions JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE tool_calls ADD COLUMN IF NOT EXISTS review_priority TEXT NOT NULL DEFAULT '';
ALTER TABLE tool_calls ADD COLUMN IF NOT EXISTS agent_trace JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE tool_calls ALTER COLUMN confidence TYPE DOUBLE PRECISION;
ALTER TABLE tool_calls ADD COLUMN IF NOT EXISTS hmac_version INTEGER NOT NULL DEFAULT 1;
CREATE INDEX IF NOT EXISTS idx_tool_calls_session ON tool_calls(session_id);
DROP INDEX IF EXISTS idx_tool_calls_session_seq;
CREATE UNIQUE INDEX IF NOT EXISTS uq_tool_calls_session_seq ON tool_calls(session_id, session_seq);
CREATE UNIQUE INDEX IF NOT EXISTS uq_tool_calls_host_call
ON tool_calls(host_id, tool_call_id)
WHERE tool_call_id IS NOT NULL AND tool_call_id != '';
CREATE INDEX IF NOT EXISTS idx_tool_calls_group ON tool_calls(group_id);

CREATE TABLE IF NOT EXISTS decision_deliveries (
    id            BIGSERIAL PRIMARY KEY,
    host_id       TEXT NOT NULL,
    tool_call_id  TEXT NOT NULL,
    decision_id   TEXT NOT NULL,
    action        TEXT NOT NULL,
    status        TEXT NOT NULL,
    reason        TEXT NOT NULL DEFAULT '',
    ts            TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_decision_deliveries_call
ON decision_deliveries(host_id, tool_call_id, id);

CREATE TABLE IF NOT EXISTS approval_reviews (
    id            BIGSERIAL PRIMARY KEY,
    host_id       TEXT NOT NULL,
    tool_call_id  TEXT NOT NULL,
    reviewer      TEXT NOT NULL,
    stage         TEXT NOT NULL,
    reason        TEXT NOT NULL DEFAULT '',
    ts            TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_approval_reviews_call
ON approval_reviews(host_id, tool_call_id, id);

CREATE TABLE IF NOT EXISTS model_runs (
    id          SERIAL PRIMARY KEY,
    session_id  TEXT,
    host_id     TEXT,
    group_id    TEXT,
    run_id      TEXT,
    ts          TEXT,
    phase       TEXT,
    intent      TEXT,
    provider    TEXT,
    model       TEXT,
    principal   TEXT,
    outcome     TEXT,
    duration_ms INTEGER
);
ALTER TABLE model_runs ADD COLUMN IF NOT EXISTS group_id TEXT;
ALTER TABLE model_runs ADD COLUMN IF NOT EXISTS provider TEXT;
ALTER TABLE model_runs ADD COLUMN IF NOT EXISTS model TEXT;
ALTER TABLE model_runs ADD COLUMN IF NOT EXISTS principal TEXT;
ALTER TABLE model_runs ADD COLUMN IF NOT EXISTS outcome TEXT;
ALTER TABLE model_runs ADD COLUMN IF NOT EXISTS duration_ms INTEGER;
CREATE INDEX IF NOT EXISTS idx_model_runs_session ON model_runs(session_id);
CREATE INDEX IF NOT EXISTS idx_model_runs_ts ON model_runs(ts);

CREATE TABLE IF NOT EXISTS dataflow_edges (
    id                  SERIAL PRIMARY KEY,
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

CREATE TABLE IF NOT EXISTS alerts (
    id          SERIAL PRIMARY KEY,
    ts          TEXT,
    session_id  TEXT,
    host_id     TEXT,
    host_name   TEXT,
    source      TEXT,
    kind        TEXT,
    detail      TEXT
);
CREATE INDEX IF NOT EXISTS idx_alerts_session ON alerts(session_id);

CREATE TABLE IF NOT EXISTS eval_runs (
    id             SERIAL PRIMARY KEY,
    corpus_version TEXT,
    recall         REAL,
    fpr            REAL,
    n_positive     INTEGER,
    n_negative     INTEGER,
    ran_at         TEXT
);

CREATE TABLE IF NOT EXISTS watcher_diagnostics (
    id               BIGSERIAL PRIMARY KEY,
    ts               TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    session_id       TEXT,
    tool_name        TEXT,
    model            TEXT,
    attempted_models JSONB NOT NULL DEFAULT '[]'::jsonb,
    budget_ms        INTEGER,
    latency_ms       INTEGER,
    outcome          TEXT,
    degradation      TEXT,
    decision         TEXT,
    severity         TEXT,
    confidence       DOUBLE PRECISION,
    signals          JSONB NOT NULL DEFAULT '[]'::jsonb,
    reason           TEXT,
    error            TEXT,
    sent             JSONB NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX IF NOT EXISTS idx_watcher_diagnostics_ts
ON watcher_diagnostics(ts);

CREATE TABLE IF NOT EXISTS audit_tips (
    session_id TEXT PRIMARY KEY,
    count      INTEGER NOT NULL DEFAULT 0,
    tip        TEXT NOT NULL DEFAULT '',
    mac        TEXT NOT NULL DEFAULT ''
);
