"""轻量版本化迁移框架（DESIGN 14.3 第 3 项）。

以 ``schema_migrations`` 表记录已应用迁移；每条迁移是 (name, 幂等 SQL)，
启动时按序在单事务里应用未执行的迁移。只做增量结构变更；业务数据迁移在
正式发布路径建立前，开发库允许直接重建（开发期可变性原则）。
"""

from __future__ import annotations

from log import get_logger
from store.pg import get_pool

_log = get_logger(__name__)

MIGRATIONS: list[tuple[str, str]] = [
    (
        "2026-07-31-drop-agents-legacy-config",
        "ALTER TABLE agents DROP COLUMN IF EXISTS config;",
    ),
    (
        "2026-07-31-drop-legacy-rbac-tables",
        "DROP TABLE IF EXISTS roles; DROP TABLE IF EXISTS role_grants;",
    ),
    (
        "2026-07-31-drop-legacy-rbac-user-tables",
        "DROP TABLE IF EXISTS users CASCADE; DROP TABLE IF EXISTS user_roles CASCADE; "
        "DROP TABLE IF EXISTS user_sessions CASCADE; "
        "DROP TABLE IF EXISTS user_group_scopes CASCADE;",
    ),
    (
        "2026-07-31-rule-exceptions",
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
        CREATE INDEX IF NOT EXISTS idx_rule_exceptions_rule
            ON rule_exceptions(rule_id);
        """,
    ),
    (
        "2026-07-31-rule-versions",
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
        """,
    ),
    (
        "2026-08-01-multi-operator-auth",
        """
        ALTER TABLE admin_user DROP CONSTRAINT IF EXISTS admin_user_id_check;
        ALTER TABLE admin_user ADD COLUMN IF NOT EXISTS role TEXT NOT NULL DEFAULT 'admin';
        ALTER TABLE admin_user ADD COLUMN IF NOT EXISTS active BOOLEAN NOT NULL DEFAULT TRUE;
        ALTER TABLE admin_sessions ADD COLUMN IF NOT EXISTS user_id SMALLINT;
        UPDATE admin_sessions SET user_id = 1 WHERE user_id IS NULL;
        """,
    ),
    (
        "2026-08-01-notification-attempts",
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
        CREATE INDEX IF NOT EXISTS idx_notification_attempts_call
            ON notification_attempts(tool_call_id, id);
        """,
    ),
    (
        "2026-08-01-pending-asks",
        """
        CREATE TABLE IF NOT EXISTS pending_asks (
            tool_call_id TEXT PRIMARY KEY,
            host_id      TEXT NOT NULL DEFAULT '',
            item         JSONB NOT NULL DEFAULT '{}'::jsonb,
            claimed_by   TEXT NOT NULL DEFAULT '',
            created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        CREATE INDEX IF NOT EXISTS idx_pending_asks_claimed
            ON pending_asks(claimed_by, created_at);
        """,
    ),
]


async def migrate() -> list[str]:
    """应用所有未执行的迁移，返回本次应用的迁移名列表。"""
    pool = await get_pool()
    applied: list[str] = []
    async with pool.acquire() as conn:
        await conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            " name TEXT PRIMARY KEY,"
            " applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW())"
        )
        for name, sql in MIGRATIONS:
            exists = await conn.fetchval(
                "SELECT 1 FROM schema_migrations WHERE name=$1", name
            )
            if exists:
                continue
            async with conn.transaction():
                await conn.execute(sql)
                await conn.execute(
                    "INSERT INTO schema_migrations (name) VALUES ($1)", name
                )
            applied.append(name)
            _log.info("migration applied: %s", name)
    return applied
