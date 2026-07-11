"""Global test fixtures — PostgreSQL store cleanup."""
import pytest
from agentjudge.store.pg import get_pool
from agentjudge.skill.store import SkillStore
from agentjudge.audit.store import AuditStore

_ALL_TABLES = [
    "tool_calls", "sessions", "model_runs", "dataflow_edges",
    "alerts", "audit_tips", "eval_runs",
    "rules_active", "rule_candidates",
    "agents", "agent_groups",
    "skill_contract", "skill_info",
    "config_global",
]

_TRUNCATE_SQL = f"TRUNCATE TABLE {', '.join(_ALL_TABLES)} RESTART IDENTITY CASCADE"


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
    """Clean all PG tables at session start and end."""
    await _clear_all()
    yield
    await _clear_all()
