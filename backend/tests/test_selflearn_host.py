import pytest
from agentjudge.rules.store import RulesStore
from agentjudge.store.store_pg import HostRegistry
from agentjudge.store.pg import get_pool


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


async def test_candidate_carries_host_id(store):
    assert await store.enqueue_candidate(r"mkfs\.", "bash", "format", 0.95, "static", host_id="h1")
    cand = (await store.list_rules())["pending"][0]
    assert cand["host_id"] == "h1"


async def test_approve_to_host_writes_added(store, registry):
    h = await registry.add("A", "x:1", "")
    await store.enqueue_candidate(r"mkfs\.", "bash", "format", 0.95, "static", host_id=h["id"])
    cid = (await store.list_rules())["pending"][0]["id"]
    out = await store.approve(cid, scope="host")
    assert out["scope"] == "host"
    await registry.set_host_config(h["id"], {
        "rules": {"added": [{"id": str(out["id"]), "pattern": out["pattern"],
                              "source": out["source"], "reason": out.get("reason", "")}]}
    })
    added = registry.host_config(h["id"]).get("rules", {}).get("added", [])
    assert added and added[0]["pattern"] == r"mkfs\."
    pending = (await store.list_rules())["pending"]
    assert pending == []


async def test_approve_global_still_writes_active(store):
    await store.enqueue_candidate(r"mkfs\.", "bash", "format", 0.95, "static", host_id="h1")
    cid = (await store.list_rules())["pending"][0]["id"]
    out = await store.approve(cid, scope="global")
    assert out["scope"] == "global"
    assert (await store.list_rules())["active"][0]["pattern"] == r"mkfs\."
