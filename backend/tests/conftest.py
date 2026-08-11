"""Global test fixtures — isolated PostgreSQL test-store cleanup."""
import os
import tempfile
from pathlib import Path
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

# 外部审计锚点是审计链的强制前提（audit/store.py init 未配置即拒绝启动）。
# 测试环境使用独立的临时锚点文件；需要自定义锚点的用例（如整库删除检测）
# 通过 monkeypatch.setenv 覆盖，此处 setdefault 不干扰它们。
os.environ.setdefault(
    "AGENTJUDGE_AUDIT_ANCHOR_FILE",
    os.path.join(tempfile.gettempdir(), "agentjudge-test-audit-anchor"),
)
from store.migrations import migrate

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


async def _init_schema() -> None:
    """Apply migrations, then initialise store caches and seed rows."""
    await migrate()
    # A previous interrupted test process may leave both rows and its external
    # anchor behind. Clear them as one state before AuditStore performs its
    # mandatory startup verification.
    await _clear_all()
    for cls in (ConfigStore, CredentialStore, AuthStore, HostRegistry, AuditStore,
                RulesStore, SkillStore, ApprovalStateStore, ReviewStore,
                CrossSessionRegistry):
        store = cls()
        await store.init()


async def _clear_all() -> None:
    """Truncate all tables to avoid cross-test leakage."""
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute(_TRUNCATE_SQL)
    # 外部审计锚点与库内数据一一对应：TRUNCATE 后必须同步清空锚点文件，
    # 否则上一测试留下的外部 tip 会让本测试误判「整库被删」。
    anchor = os.environ.get("AGENTJUDGE_AUDIT_ANCHOR_FILE", "").strip()
    if anchor:
        try:
            Path(anchor).unlink(missing_ok=True)
        except OSError:
            pass

@pytest.fixture(autouse=True)
async def clean_db(request) -> None:
    """Truncate all tables before each test to prevent data leaks."""
    if request.node.get_closest_marker("no_db") is not None:
        yield
        return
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
async def _cleanup_session(request) -> None:
    """Init schema then clean all PG tables at session start and end."""
    needs_database = any(
        item.get_closest_marker("no_db") is None
        for item in request.session.items
    )
    if not needs_database:
        yield
        return
    _assert_test_database()
    await _init_schema()
    yield
    await _clear_all()
