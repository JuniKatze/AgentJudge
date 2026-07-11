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
CREATE INDEX IF NOT EXISTS idx_tool_calls_session_seq ON tool_calls(session_id, session_seq);

CREATE TABLE IF NOT EXISTS model_runs (
    id          SERIAL PRIMARY KEY,
    session_id  TEXT,
    host_id     TEXT,
    run_id      TEXT,
    ts          TEXT,
    phase       TEXT,
    intent      TEXT
);
CREATE INDEX IF NOT EXISTS idx_model_runs_session ON model_runs(session_id);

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

CREATE TABLE IF NOT EXISTS audit_tips (
    session_id TEXT PRIMARY KEY,
    count      INTEGER NOT NULL DEFAULT 0,
    tip        TEXT NOT NULL DEFAULT '',
    mac        TEXT NOT NULL DEFAULT ''
);
