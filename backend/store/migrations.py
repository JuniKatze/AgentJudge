"""Forward-only, checksummed database migrations.

Every migration is applied transactionally and its SQL checksum is persisted.
Changing an already-applied migration fails startup instead of silently
creating schema drift. Production rollback is backup/restore plus the previous
application image; destructive reverse SQL is intentionally not synthesized.
"""

from __future__ import annotations

import hashlib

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
    (
        "2026-08-05-tool-calls-review-priority",
        """
        ALTER TABLE tool_calls ADD COLUMN IF NOT EXISTS review_priority TEXT NOT NULL DEFAULT '';
        ALTER TABLE tool_calls ADD COLUMN IF NOT EXISTS agent_trace JSONB NOT NULL DEFAULT '[]'::jsonb;
        """,
    ),
    (
        "2026-08-05-tool-calls-confidence-double",
        """
        ALTER TABLE tool_calls ALTER COLUMN confidence TYPE DOUBLE PRECISION;
        """,
    ),
    (
        "2026-08-05-signed-decision-uses",
        """
        CREATE TABLE IF NOT EXISTS signed_decision_uses (
            token_hash   TEXT PRIMARY KEY,
            used_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        """,
    ),
]


def _checksum(sql: str) -> str:
    return hashlib.sha256(sql.encode("utf-8")).hexdigest()


async def migration_status() -> list[dict]:
    """Return ordered applied/pending/drift state without changing the schema."""
    pool = await get_pool()
    async with pool.acquire() as conn:
        exists = await conn.fetchval(
            "SELECT to_regclass('public.schema_migrations') IS NOT NULL"
        )
        if not exists:
            applied = {}
        else:
            has_checksum = await conn.fetchval(
                "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
                "WHERE table_schema='public' AND table_name='schema_migrations' "
                "AND column_name='checksum')"
            )
            if has_checksum:
                rows = await conn.fetch("SELECT name, checksum FROM schema_migrations")
                applied = {row["name"]: str(row["checksum"] or "") for row in rows}
            else:
                rows = await conn.fetch("SELECT name FROM schema_migrations")
                applied = {row["name"]: "" for row in rows}
    return [
        {
            "name": name,
            "status": (
                "pending" if name not in applied else
                "applied" if not applied[name] or applied[name] == _checksum(sql) else
                "drift"
            ),
            "checksum": _checksum(sql),
        }
        for name, sql in MIGRATIONS
    ]


async def migrate() -> list[str]:
    """应用所有未执行的迁移，返回本次应用的迁移名列表。"""
    pool = await get_pool()
    applied: list[str] = []
    async with pool.acquire() as conn:
        await conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            " name TEXT PRIMARY KEY,"
            " checksum TEXT NOT NULL DEFAULT '',"
            " applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW())"
        )
        await conn.execute(
            "ALTER TABLE schema_migrations ADD COLUMN IF NOT EXISTS "
            "checksum TEXT NOT NULL DEFAULT ''"
        )
        for name, sql in MIGRATIONS:
            stored_checksum = await conn.fetchval(
                "SELECT checksum FROM schema_migrations WHERE name=$1", name
            )
            checksum = _checksum(sql)
            if stored_checksum is not None:
                if stored_checksum and stored_checksum != checksum:
                    raise RuntimeError(
                        f"applied migration checksum mismatch: {name}; "
                        "restore the released migration or database backup"
                    )
                if not stored_checksum:
                    await conn.execute(
                        "UPDATE schema_migrations SET checksum=$2 WHERE name=$1",
                        name, checksum,
                    )
                continue
            async with conn.transaction():
                await conn.execute(sql)
                await conn.execute(
                    "INSERT INTO schema_migrations (name, checksum) VALUES ($1,$2)",
                    name, checksum,
                )
            applied.append(name)
            _log.info("migration applied: %s", name)
    return applied
