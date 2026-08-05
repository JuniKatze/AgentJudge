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

_ALL_TABLES = [
    "approval_state_changes", "approval_states", "approval_reviews",
    "decision_deliveries", "tool_calls", "sessions", "model_runs", "dataflow_edges",
    "alerts", "audit_tips", "eval_runs", "review_items", "pending_asks",
    "rules_active", "rule_candidates",
    "agents", "agent_groups", "setting_changes",
    "credential_changes", "system_credentials",
    "skill_deployments", "skill_scans", "skill_contract", "skill_info",
    "auth_events", "admin_sessions", "admin_user",
    "config_global",
]

_TRUNCATE_SQL = f"TRUNCATE TABLE {', '.join(_ALL_TABLES)} RESTART IDENTITY CASCADE"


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
                RulesStore, SkillStore, ApprovalStateStore, ReviewStore):
        store = cls()
        await store.init()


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


@pytest.fixture(scope="session", autouse=True)
async def _cleanup_session() -> None:
    """Init schema then clean all PG tables at session start and end."""
    await _init_schema()
    await _clear_all()
    yield
    await _clear_all()
