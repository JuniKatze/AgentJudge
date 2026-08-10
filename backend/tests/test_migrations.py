"""版本化迁移框架测试。"""

from store.migrations import migrate, migration_status
from store.pg import RuntimeLease, get_pool


async def test_migrate_applies_and_is_idempotent():
    first = await migrate()
    assert isinstance(first, list)
    second = await migrate()
    assert second == []  # 幂等：第二次无待应用迁移


async def test_migrate_created_exception_and_version_tables():
    await migrate()
    pool = await get_pool()
    async with pool.acquire() as conn:
        exceptions = await conn.fetchval(
            "SELECT COUNT(*) FROM information_schema.tables "
            "WHERE table_name='rule_exceptions'"
        )
        versions = await conn.fetchval(
            "SELECT COUNT(*) FROM information_schema.tables "
            "WHERE table_name='rule_versions'"
        )
        has_migrations = await conn.fetchval(
            "SELECT COUNT(*) FROM information_schema.tables "
            "WHERE table_name='schema_migrations'"
        )
    assert exceptions == 1
    assert versions == 1
    assert has_migrations == 1


async def test_migrations_are_checksummed_and_reported():
    await migrate()
    status = await migration_status()
    assert status
    assert {item["status"] for item in status} == {"applied"}
    pool = await get_pool()
    async with pool.acquire() as conn:
        missing = await conn.fetchval(
            "SELECT COUNT(*) FROM schema_migrations WHERE checksum=''"
        )
    assert missing == 0


async def test_ledger_migration_owns_indexed_timestamps_and_stable_cursor_ids():
    await migrate()
    pool = await get_pool()
    async with pool.acquire() as conn:
        columns = {
            (row["table_name"], row["column_name"])
            for row in await conn.fetch(
                "SELECT table_name,column_name FROM information_schema.columns "
                "WHERE (table_name='tool_calls' AND column_name='ts_at') "
                "   OR (table_name='model_runs' AND column_name='ts_at') "
                "   OR (table_name='approval_states' AND column_name='ledger_id')"
            )
        }
        indexes = {
            row["indexname"] for row in await conn.fetch(
                "SELECT indexname FROM pg_indexes WHERE indexname=ANY($1::text[])",
                ["idx_tool_calls_ledger", "idx_model_runs_ledger",
                 "idx_approval_states_ledger", "uq_approval_states_ledger_id"],
            )
        }
    assert columns == {
        ("tool_calls", "ts_at"), ("model_runs", "ts_at"),
        ("approval_states", "ledger_id"),
    }
    assert indexes == {
        "idx_tool_calls_ledger", "idx_model_runs_ledger",
        "idx_approval_states_ledger", "uq_approval_states_ledger_id",
    }


async def test_rule_actions_are_constrained_to_safe_runtime_semantics():
    await migrate()
    pool = await get_pool()
    async with pool.acquire() as conn:
        constraints = {
            row["constraint_name"] for row in await conn.fetch(
                "SELECT constraint_name FROM information_schema.table_constraints "
                "WHERE constraint_name=ANY($1::text[])",
                ["rule_candidates_action_check", "rules_active_action_check",
                 "rule_versions_action_check"],
            )
        }
    assert constraints == {
        "rule_candidates_action_check", "rules_active_action_check",
        "rule_versions_action_check",
    }


async def test_runtime_lease_is_single_owner_and_releasable():
    first = RuntimeLease("agentjudge:test-runtime-lease")
    second = RuntimeLease("agentjudge:test-runtime-lease")
    assert await first.acquire() is True
    try:
        assert await second.acquire() is False
    finally:
        await first.release()
    assert await second.acquire() is True
    await second.release()
