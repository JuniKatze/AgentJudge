"""规则例外审批与版本回滚（DESIGN 14.3 第 4 项）测试。"""

import pytest
from engine.repository import RulesStore
from store.pg import get_pool


async def _clear():
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM rules_active")
        await conn.execute("DELETE FROM rule_candidates")
        await conn.execute("DELETE FROM rule_exceptions")
        await conn.execute("DELETE FROM rule_versions")


@pytest.fixture
async def store():
    await _clear()
    store = RulesStore()
    await store.init()
    return store


async def _activate(store, pattern=r"cat\s+/etc/shadow"):
    assert await store.enqueue_candidate(pattern, "bash", "读取口令", 0.95, "static")
    candidate = (await store.list_rules())["candidate"][0]
    await store.start_shadow(candidate["id"], "production")
    return await store.approve(candidate["id"], scope="group", scope_id="production")


async def test_group_exception_excludes_rule_for_that_group_only(store):
    active = await _activate(store)
    assert store.effective_rules("production") != []
    assert store.effective_rules("other") == []

    exc = await store.create_exception(
        active["id"], scope_type="group", scope_id="production",
        reason="临时豁免", actor="admin",
    )
    assert exc is not None
    assert store.effective_rules("production") == []
    assert store.effective_rules("other") == []

    await store.revoke_exception(exc["id"], actor="admin")
    assert store.effective_rules("production") != []


async def test_global_exception_disables_rule_everywhere(store):
    active = await _activate(store)
    await store.create_exception(
        active["id"], scope_type="global", reason="全局限免", actor="admin"
    )
    assert store.effective_rules("production") == []
    assert store.effective_rules("anything") == []


async def test_mandatory_rule_cannot_be_excepted(store):
    """H1: 强制规则是安全地板,任何例外都不能使其失效。"""
    assert await store.enqueue_candidate(r"cat\s+/etc/shadow", "bash", "读取口令", 0.95, "static")
    candidate = (await store.list_rules())["candidate"][0]
    await store.start_shadow(candidate["id"], "production")
    active = await store.approve(candidate["id"], scope="global", mandatory=True)
    with pytest.raises(ValueError, match="强制规则不允许创建例外"):
        await store.create_exception(active["id"], scope_type="global", actor="admin")
    assert store.effective_rules("production") != []


async def test_expired_exception_does_not_apply(store):
    from datetime import datetime, timedelta, timezone
    active = await _activate(store)
    expired = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    await store.create_exception(
        active["id"], scope_type="global",
        expires_at=expired, actor="admin",
    )
    assert store.effective_rules("production") != []


async def test_versions_recorded_and_rollback(store):
    active = await _activate(store)
    versions = await store.rule_versions(active["id"])
    assert len(versions) == 1
    assert versions[0]["version"] == 1

    rolled = await store.rollback_rule(active["id"], to_version=1, actor="admin")
    assert rolled is not None
    assert int(rolled["version"]) == 2
    assert await store.rollback_rule(active["id"], to_version=99) is None
