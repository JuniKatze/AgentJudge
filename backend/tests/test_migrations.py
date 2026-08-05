"""版本化迁移框架（DESIGN 14.3 第 3 项）测试。"""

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
