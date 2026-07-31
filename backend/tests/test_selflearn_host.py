import pytest
from engine.repository import RulesStore
from setting.service import HostRegistry
from store.pg import get_pool


async def _clear():
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM rules_active")
        await conn.execute("DELETE FROM rule_candidates")
        await conn.execute("DELETE FROM agents")
        await conn.execute("DELETE FROM agent_groups")


@pytest.fixture
async def store():
    await _clear()
    s = RulesStore()
    await s.init()
    return s


@pytest.fixture
async def registry():
    await _clear()
    r = HostRegistry()
    await r.init()
    return r


async def test_candidate_carries_origin_group(store):
    assert await store.enqueue_candidate(
        r"mkfs\.", "bash", "format", 0.95, "static",
        host_id="h1", group_id="production",
    )
    cand = (await store.list_rules())["pending"][0]
    assert cand["host_id"] == "h1"
    assert cand["origin_group_id"] == "production"


async def test_approve_to_group_enters_central_repository(store, registry):
    group = await registry.add_group("production")
    h = await registry.add("A", "x:1", "", group_id=group["id"])
    await store.enqueue_candidate(
        r"mkfs\.", "bash", "format", 0.95, "static",
        host_id=h["id"], group_id=group["id"],
    )
    cid = (await store.list_rules())["pending"][0]["id"]
    await store.start_shadow(cid, group["id"])
    out = await store.approve(cid, scope="group", scope_id=group["id"])
    assert out["scope_type"] == "group"
    assert out["scope_id"] == group["id"]
    assert store.effective_rules(group["id"])[0]["pattern"] == r"mkfs\."
    assert store.effective_rules("another-group") == []
    pending = (await store.list_rules())["pending"]
    assert pending == []


async def test_approve_global_still_writes_active(store):
    await store.enqueue_candidate(r"mkfs\.", "bash", "format", 0.95, "static", host_id="h1")
    cid = (await store.list_rules())["pending"][0]["id"]
    await store.start_shadow(cid)
    out = await store.approve(cid, scope="global")
    assert out["scope_type"] == "global"
    assert (await store.list_rules())["active"][0]["pattern"] == r"mkfs\."
