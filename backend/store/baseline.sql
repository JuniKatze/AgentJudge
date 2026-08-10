-- AgentJudge baseline schema.
-- This is a forward-only migration source. Once released, never edit it;
-- append a new migration in migrations.py instead.

-- Source: backend/setting/service.py
CREATE TABLE IF NOT EXISTS config_global (
    id     INTEGER PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    config JSONB NOT NULL DEFAULT '{}'::jsonb,
    version BIGINT NOT NULL DEFAULT 1
);
ALTER TABLE config_global ADD COLUMN IF NOT EXISTS version BIGINT NOT NULL DEFAULT 1;

CREATE TABLE IF NOT EXISTS agent_groups (
    id     TEXT PRIMARY KEY,
    name   TEXT NOT NULL DEFAULT '',
    config JSONB NOT NULL DEFAULT '{}'::jsonb,
    version BIGINT NOT NULL DEFAULT 1
);
ALTER TABLE agent_groups ADD COLUMN IF NOT EXISTS version BIGINT NOT NULL DEFAULT 1;

CREATE TABLE IF NOT EXISTS agents (
    id       TEXT PRIMARY KEY,
    name     TEXT NOT NULL DEFAULT '',
    address  TEXT NOT NULL DEFAULT '',
    token    TEXT NOT NULL DEFAULT '',
    enabled  BOOLEAN NOT NULL DEFAULT TRUE,
    group_id TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_agents_group_id ON agents(group_id);

CREATE TABLE IF NOT EXISTS setting_changes (
    id          BIGSERIAL PRIMARY KEY,
    scope_type  TEXT NOT NULL,
    scope_id    TEXT NOT NULL DEFAULT '',
    version     BIGINT NOT NULL,
    old_value   JSONB NOT NULL DEFAULT '{}'::jsonb,
    new_value   JSONB NOT NULL DEFAULT '{}'::jsonb,
    actor       TEXT NOT NULL DEFAULT '',
    reason      TEXT NOT NULL DEFAULT '',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Source: backend/setting/auth.py
CREATE TABLE IF NOT EXISTS admin_user (
    id SMALLSERIAL PRIMARY KEY, username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL, avatar_mime TEXT NOT NULL DEFAULT '',
    avatar_data BYTEA, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
ALTER TABLE admin_user DROP CONSTRAINT IF EXISTS admin_user_id_check;
ALTER TABLE admin_user ADD COLUMN IF NOT EXISTS role TEXT NOT NULL DEFAULT 'admin';
ALTER TABLE admin_user ADD COLUMN IF NOT EXISTS active BOOLEAN NOT NULL DEFAULT TRUE;
CREATE TABLE IF NOT EXISTS admin_sessions (
    session_id UUID PRIMARY KEY, token_hash TEXT NOT NULL UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), expires_at TIMESTAMPTZ NOT NULL,
    last_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), revoked_at TIMESTAMPTZ
);
ALTER TABLE admin_sessions ADD COLUMN IF NOT EXISTS user_id SMALLINT;
CREATE INDEX IF NOT EXISTS idx_admin_sessions_active
    ON admin_sessions (token_hash, expires_at) WHERE revoked_at IS NULL;
CREATE TABLE IF NOT EXISTS auth_events (
    id BIGSERIAL PRIMARY KEY, event TEXT NOT NULL,
    username TEXT NOT NULL DEFAULT '', remote_addr TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '', created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Source: backend/setting/credentials.py
CREATE TABLE IF NOT EXISTS system_credentials (
    name        TEXT PRIMARY KEY,
    ciphertext  BYTEA NOT NULL,
    last_four   TEXT NOT NULL DEFAULT '',
    version     BIGINT NOT NULL DEFAULT 1,
    status      TEXT NOT NULL DEFAULT 'active',
    rotated_by  TEXT NOT NULL DEFAULT '',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
ALTER TABLE system_credentials ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'active';
CREATE TABLE IF NOT EXISTS credential_changes (
    id          BIGSERIAL PRIMARY KEY,
    name        TEXT NOT NULL,
    action      TEXT NOT NULL,
    version     BIGINT NOT NULL,
    last_four   TEXT NOT NULL DEFAULT '',
    actor       TEXT NOT NULL DEFAULT '',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Source: backend/engine/repository.py
CREATE TABLE IF NOT EXISTS rule_candidates (
    id                   SERIAL PRIMARY KEY,
    pattern              TEXT NOT NULL,
    source_tool          TEXT NOT NULL DEFAULT '',
    reason               TEXT NOT NULL DEFAULT '',
    confidence           REAL NOT NULL DEFAULT 0,
    rule_type            TEXT NOT NULL DEFAULT 'static',
    created_at           TEXT NOT NULL,
    status               TEXT NOT NULL DEFAULT 'candidate',
    host_id              TEXT NOT NULL DEFAULT '',
    origin_group_id      TEXT NOT NULL DEFAULT '',
    suggested_scope_type TEXT NOT NULL DEFAULT 'group',
    suggested_scope_id   TEXT NOT NULL DEFAULT '',
    action               TEXT NOT NULL DEFAULT 'deny',
    severity             TEXT NOT NULL DEFAULT 'high',
    evidence             JSONB NOT NULL DEFAULT '[]'::jsonb,
    shadow_hits          INTEGER NOT NULL DEFAULT 0,
    false_positives      INTEGER NOT NULL DEFAULT 0,
    support_count        INTEGER NOT NULL DEFAULT 1,
    reviewed_by          TEXT NOT NULL DEFAULT '',
    updated_at           TEXT NOT NULL DEFAULT ''
);

ALTER TABLE rule_candidates ADD COLUMN IF NOT EXISTS origin_group_id TEXT NOT NULL DEFAULT '';
ALTER TABLE rule_candidates ADD COLUMN IF NOT EXISTS suggested_scope_type TEXT NOT NULL DEFAULT 'group';
ALTER TABLE rule_candidates ADD COLUMN IF NOT EXISTS suggested_scope_id TEXT NOT NULL DEFAULT '';
ALTER TABLE rule_candidates ADD COLUMN IF NOT EXISTS action TEXT NOT NULL DEFAULT 'deny';
ALTER TABLE rule_candidates ADD COLUMN IF NOT EXISTS severity TEXT NOT NULL DEFAULT 'high';
ALTER TABLE rule_candidates ADD COLUMN IF NOT EXISTS evidence JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE rule_candidates ADD COLUMN IF NOT EXISTS shadow_hits INTEGER NOT NULL DEFAULT 0;
ALTER TABLE rule_candidates ADD COLUMN IF NOT EXISTS false_positives INTEGER NOT NULL DEFAULT 0;
ALTER TABLE rule_candidates ADD COLUMN IF NOT EXISTS support_count INTEGER NOT NULL DEFAULT 1;
ALTER TABLE rule_candidates ADD COLUMN IF NOT EXISTS reviewed_by TEXT NOT NULL DEFAULT '';
ALTER TABLE rule_candidates ADD COLUMN IF NOT EXISTS updated_at TEXT NOT NULL DEFAULT '';
UPDATE rule_candidates SET status = 'candidate' WHERE status = 'pending';

CREATE TABLE IF NOT EXISTS rules_active (
    id            SERIAL PRIMARY KEY,
    pattern       TEXT NOT NULL,
    source        TEXT NOT NULL DEFAULT '',
    reason        TEXT NOT NULL DEFAULT '',
    confidence    REAL NOT NULL DEFAULT 0,
    rule_type     TEXT NOT NULL DEFAULT 'static',
    created_at    TEXT NOT NULL,
    name          TEXT NOT NULL DEFAULT '',
    tool_selector TEXT NOT NULL DEFAULT '*',
    action        TEXT NOT NULL DEFAULT 'deny',
    severity      TEXT NOT NULL DEFAULT 'high',
    scope_type    TEXT NOT NULL DEFAULT 'global',
    scope_id      TEXT NOT NULL DEFAULT '',
    mandatory     BOOLEAN NOT NULL DEFAULT FALSE,
    status        TEXT NOT NULL DEFAULT 'active',
    version       INTEGER NOT NULL DEFAULT 1,
    evidence      JSONB NOT NULL DEFAULT '[]'::jsonb,
    reviewed_by   TEXT NOT NULL DEFAULT '',
    updated_at    TEXT NOT NULL DEFAULT '',
    expires_at    TEXT
);

CREATE TABLE IF NOT EXISTS rule_exceptions (
    id         BIGSERIAL PRIMARY KEY,
    rule_id    INTEGER NOT NULL,
    scope_type TEXT NOT NULL DEFAULT 'group',
    scope_id   TEXT NOT NULL DEFAULT '',
    reason     TEXT NOT NULL DEFAULT '',
    expires_at TEXT,
    created_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT '',
    revoked_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_rule_exceptions_rule
    ON rule_exceptions(rule_id);

CREATE TABLE IF NOT EXISTS rule_versions (
    id            BIGSERIAL PRIMARY KEY,
    rule_id       INTEGER NOT NULL,
    version       INTEGER NOT NULL,
    pattern       TEXT NOT NULL,
    tool_selector TEXT NOT NULL DEFAULT '*',
    action        TEXT NOT NULL DEFAULT 'deny',
    severity      TEXT NOT NULL DEFAULT 'high',
    reason        TEXT NOT NULL DEFAULT '',
    mandatory     BOOLEAN NOT NULL DEFAULT FALSE,
    scope_type    TEXT NOT NULL DEFAULT 'global',
    scope_id      TEXT NOT NULL DEFAULT '',
    saved_by      TEXT NOT NULL DEFAULT '',
    saved_at      TEXT NOT NULL DEFAULT ''
);
ALTER TABLE rule_versions ADD COLUMN IF NOT EXISTS pattern TEXT NOT NULL DEFAULT '';
ALTER TABLE rule_versions ADD COLUMN IF NOT EXISTS tool_selector TEXT NOT NULL DEFAULT '*';
ALTER TABLE rule_versions ADD COLUMN IF NOT EXISTS action TEXT NOT NULL DEFAULT 'deny';
ALTER TABLE rule_versions ADD COLUMN IF NOT EXISTS severity TEXT NOT NULL DEFAULT 'high';
ALTER TABLE rule_versions ADD COLUMN IF NOT EXISTS reason TEXT NOT NULL DEFAULT '';
ALTER TABLE rule_versions ADD COLUMN IF NOT EXISTS mandatory BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE rule_versions ADD COLUMN IF NOT EXISTS scope_type TEXT NOT NULL DEFAULT 'global';
ALTER TABLE rule_versions ADD COLUMN IF NOT EXISTS scope_id TEXT NOT NULL DEFAULT '';
ALTER TABLE rule_versions ADD COLUMN IF NOT EXISTS saved_by TEXT NOT NULL DEFAULT '';
ALTER TABLE rule_versions ADD COLUMN IF NOT EXISTS saved_at TEXT NOT NULL DEFAULT '';
ALTER TABLE rule_versions DROP COLUMN IF EXISTS event;
ALTER TABLE rule_versions DROP COLUMN IF EXISTS snapshot;
ALTER TABLE rule_versions DROP COLUMN IF EXISTS changed_by;
ALTER TABLE rule_versions DROP COLUMN IF EXISTS created_at;
CREATE INDEX IF NOT EXISTS idx_rule_versions_rule
    ON rule_versions(rule_id, version);

ALTER TABLE rules_active ADD COLUMN IF NOT EXISTS name TEXT NOT NULL DEFAULT '';
ALTER TABLE rules_active ADD COLUMN IF NOT EXISTS tool_selector TEXT NOT NULL DEFAULT '*';
ALTER TABLE rules_active ADD COLUMN IF NOT EXISTS action TEXT NOT NULL DEFAULT 'deny';
ALTER TABLE rules_active ADD COLUMN IF NOT EXISTS severity TEXT NOT NULL DEFAULT 'high';
ALTER TABLE rules_active ADD COLUMN IF NOT EXISTS scope_type TEXT NOT NULL DEFAULT 'global';
ALTER TABLE rules_active ADD COLUMN IF NOT EXISTS scope_id TEXT NOT NULL DEFAULT '';
ALTER TABLE rules_active ADD COLUMN IF NOT EXISTS mandatory BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE rules_active ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'active';
ALTER TABLE rules_active ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 1;
ALTER TABLE rules_active ADD COLUMN IF NOT EXISTS evidence JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE rules_active ADD COLUMN IF NOT EXISTS reviewed_by TEXT NOT NULL DEFAULT '';
ALTER TABLE rules_active ADD COLUMN IF NOT EXISTS updated_at TEXT NOT NULL DEFAULT '';
ALTER TABLE rules_active ADD COLUMN IF NOT EXISTS expires_at TEXT;

DROP INDEX IF EXISTS idx_rules_active_pattern;
CREATE UNIQUE INDEX IF NOT EXISTS idx_rules_active_scope_pattern
ON rules_active(pattern, scope_type, scope_id) WHERE status = 'active';
CREATE INDEX IF NOT EXISTS idx_rule_candidates_status ON rule_candidates(status);
CREATE INDEX IF NOT EXISTS idx_rules_active_scope ON rules_active(status, scope_type, scope_id);

-- Source: backend/skill/store.py
CREATE TABLE IF NOT EXISTS skill_info (
    skill_id   SERIAL PRIMARY KEY,
    name       TEXT UNIQUE NOT NULL,
    version    TEXT,
    hash       TEXT,
    risk       TEXT,
    status     TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS skill_contract (
    contract_id  SERIAL PRIMARY KEY,
    skill_id     INTEGER NOT NULL,
    can          JSONB,
    must         JSONB,
    cannot       JSONB,
    trifecta     JSONB,
    decl_vs_impl TEXT,
    intent_grade TEXT,
    findings     JSONB,
    detail       JSONB,
    created_at   TEXT,
    FOREIGN KEY (skill_id) REFERENCES skill_info(skill_id)
);

CREATE INDEX IF NOT EXISTS idx_contract_skill_id ON skill_contract(skill_id);

CREATE TABLE IF NOT EXISTS skill_scans (
    scan_id         BIGSERIAL PRIMARY KEY,
    skill_name      TEXT NOT NULL,
    package_hash    TEXT NOT NULL,
    risk            TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'completed',
    scanner_version TEXT NOT NULL DEFAULT '1',
    contract        JSONB NOT NULL DEFAULT '{}'::jsonb,
    findings        JSONB NOT NULL DEFAULT '[]'::jsonb,
    scanned_at      TEXT NOT NULL,
    UNIQUE(skill_name, package_hash)
);
CREATE INDEX IF NOT EXISTS idx_skill_scans_hash ON skill_scans(package_hash);

CREATE TABLE IF NOT EXISTS skill_deployments (
    host_id       TEXT NOT NULL,
    skill_name    TEXT NOT NULL,
    package_hash  TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'active',
    last_seen_at  TEXT NOT NULL,
    PRIMARY KEY(host_id, skill_name)
);
CREATE INDEX IF NOT EXISTS idx_skill_deployments_hash
ON skill_deployments(skill_name, package_hash);

-- Source: backend/supervision/approval_store.py
CREATE TABLE IF NOT EXISTS approval_states (
    ledger_id      BIGSERIAL NOT NULL,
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
CREATE INDEX IF NOT EXISTS idx_approval_states_ledger
ON approval_states(created_at DESC, ledger_id DESC)
WHERE state IN ('received','evaluating','decided');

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

-- Source: backend/supervision/review_store.py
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

-- Source: backend/audit/schema.sql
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
    ts_at            TIMESTAMPTZ,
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
CREATE INDEX IF NOT EXISTS idx_tool_calls_ledger
ON tool_calls(ts_at DESC, id DESC) WHERE ts_at IS NOT NULL;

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
    ts_at       TIMESTAMPTZ,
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
CREATE INDEX IF NOT EXISTS idx_model_runs_ledger
ON model_runs(ts_at DESC, id DESC) WHERE phase='start' AND ts_at IS NOT NULL;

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

-- Cross-session file provenance.
CREATE TABLE IF NOT EXISTS agent_written_files (
    host_id TEXT NOT NULL,
    path TEXT NOT NULL,
    session_id TEXT NOT NULL DEFAULT '',
    tool_name TEXT NOT NULL DEFAULT '',
    ts TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (host_id, path)
);
