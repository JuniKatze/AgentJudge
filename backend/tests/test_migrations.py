"""版本化迁移框架（DESIGN 14.3 第 3 项）测试。"""

from store.migrations import migrate
from store.pg import get_pool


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
