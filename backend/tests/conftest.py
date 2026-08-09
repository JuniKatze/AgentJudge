"""Global test fixtures — isolated PostgreSQL test-store cleanup."""
import os
from urllib.parse import urlparse

import pytest
from store.pg import get_pool
from setting.service import ConfigStore, HostRegistry
from setting.credentials import CredentialStore
from setting.auth import AuthStore
from audit.store import AuditStore
from engine.repository import RulesStore
from skill.store import SkillStore
from supervision.approval_store import ApprovalStateStore
from supervision.review_store import ReviewStore
from supervision.cross_session import CrossSessionRegistry

_ALL_TABLES = [
    "approval_state_changes", "approval_states", "approval_reviews",
    "decision_deliveries", "tool_calls", "sessions", "model_runs", "dataflow_edges",
    "alerts", "audit_tips", "eval_runs", "review_items",
    "rules_active", "rule_candidates",
    "rule_exceptions", "rule_versions",
    "agents", "agent_groups", "setting_changes",
    "credential_changes", "system_credentials",
    "skill_deployments", "skill_scans", "skill_contract", "skill_info",
    "auth_events", "admin_sessions", "admin_user",
    "config_global",
    # 以下仅由迁移创建,不入任何 store.init(),需显式建表以便 TRUNCATE。
    "signed_decision_uses", "notification_attempts",
    "model_providers",
    "agent_written_files",
]

_TRUNCATE_SQL = f"TRUNCATE TABLE {', '.join(_ALL_TABLES)} RESTART IDENTITY CASCADE"

# 迁移(store/migrations.py)中创建但未纳入任何 store.init() 的表。
# 必须在清理前显式建好,否则 TRUNCATE 会因表不存在而失败。
_MISSING_TABLE_DDL = [
    """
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
    """,
    """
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
    """,
    """
    CREATE TABLE IF NOT EXISTS notification_attempts (
        id           BIGSERIAL PRIMARY KEY,
        tool_call_id TEXT NOT NULL,
        channel      TEXT NOT NULL,
        status       TEXT NOT NULL,
        error        TEXT NOT NULL DEFAULT '',
        attempt      INTEGER NOT NULL DEFAULT 1,
        created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS signed_decision_uses (
        token_hash TEXT PRIMARY KEY,
        used_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS model_providers (
        id                TEXT PRIMARY KEY,
        name              TEXT NOT NULL UNIQUE,
        api_format        TEXT NOT NULL DEFAULT 'openai',
        base_url          TEXT NOT NULL DEFAULT '',
        models            JSONB NOT NULL DEFAULT '[]'::jsonb,
        models_fetched_at TEXT,
        enabled           BOOLEAN NOT NULL DEFAULT TRUE,
        version           INTEGER NOT NULL DEFAULT 1,
        created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    """,
]


def _assert_test_database() -> None:
    """Refuse to collect or run tests against a non-test database.

    The suite truncates every AgentJudge table.  A dedicated database name is
    therefore a safety boundary, not a convention.
    """
    dsn = os.environ.get("AGENTJUDGE_DB_DSN", "")
    db_name = urlparse(dsn).path.lstrip("/").split("/", 1)[0] if dsn else ""
    if not db_name:
        db_name = os.environ.get("AGENTJUDGE_DB_NAME", "")
    if not db_name.endswith("_test"):
        raise RuntimeError(
            "Refusing destructive tests: AGENTJUDGE_DB_DSN must target a "
            "database whose name ends with '_test'."
        )


_assert_test_database()


async def _init_schema() -> None:
    """Create all tables so TRUNCATE works even before a store is used."""
    # Each store's init() is idempotent (CREATE TABLE IF NOT EXISTS).
    for cls in (ConfigStore, CredentialStore, AuthStore, HostRegistry, AuditStore,
                RulesStore, SkillStore, ApprovalStateStore, ReviewStore,
                CrossSessionRegistry):
        store = cls()
        await store.init()
    pool = await get_pool()
    async with pool.acquire() as conn:
        for ddl in _MISSING_TABLE_DDL:
            await conn.execute(ddl)


async def _clear_all() -> None:
    """Truncate all tables to avoid cross-test leakage."""
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute(_TRUNCATE_SQL)

@pytest.fixture(autouse=True)
async def clean_db() -> None:
    """Truncate all tables before each test to prevent data leaks."""
    await _clear_all()
    yield


@pytest.fixture
async def skill_store() -> SkillStore:
    """Create and initialise a SkillStore backed by the test PG."""
    store = SkillStore()
    await store.init()
    return store


@pytest.fixture
async def audit_store() -> AuditStore:
    """Create and initialise an AuditStore backed by the test PG."""
    store = AuditStore()
    await store.init()
    return store


@pytest.fixture
def frontend_dist(tmp_path, monkeypatch):
    """Provide the SPA shell required by full-app tests without a prior web build."""
    import server

    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text(
        "<!doctype html><html><body>AgentJudge test shell</body></html>",
        encoding="utf-8",
    )
    monkeypatch.setattr(server, "DIST_DIR", dist)
    return dist


@pytest.fixture(scope="session", autouse=True)
async def _cleanup_session() -> None:
    """Init schema then clean all PG tables at session start and end."""
    await _init_schema()
    await _clear_all()
    yield
    await _clear_all()
