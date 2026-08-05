import pytest
from engine.learning import validate_pattern
from engine.repository import RulesStore
from store.pg import get_pool


async def _clear():
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM rules_active")
        await conn.execute("DELETE FROM rule_candidates")


@pytest.fixture
async def store():
    await _clear()
    s = RulesStore()
    await s.init()
    return s


async def test_admission_conflicts_flags_overbroad_pattern(store):
    assert store.admission_conflicts(r"rm\s+-rf")
    assert not store.admission_conflicts(r"wget\b[^|]*\|\s*python")


async def test_approve_blocks_overbroad_rule(store):
    await store.enqueue_candidate(r"rm\s+-rf", "exec", "delete", 0.95, "static")
    cid = (await store.list_rules())["pending"][0]["id"]
    await store.start_shadow(cid)
    res = await store.approve(cid)
    assert res is not None and res.get("blocked") is True
    assert res["conflicts"]
    bundle = await store.list_rules()
    assert bundle["active"] == []
    assert len(bundle["pending"]) == 1


async def test_approve_allows_precise_rule(store):
    await store.enqueue_candidate(r"wget\b[^|]*\|\s*python", "exec", "download to python", 0.95, "static")
    cid = (await store.list_rules())["pending"][0]["id"]
    await store.start_shadow(cid)
    res = await store.approve(cid)
    assert res is not None and not res.get("blocked")
    assert res["pattern"] == r"wget\b[^|]*\|\s*python"
    assert len((await store.list_rules())["active"]) == 1


@pytest.mark.parametrize("pattern", [
    r"^(a|aa)+$",
    r"(a?)+$",
    r"(.*a){10}",
    r"(a+)\1",
    r".*prefix.*suffix",
])
def test_validate_pattern_rejects_backtracking_primitives(pattern):
    valid, reason = validate_pattern(pattern)
    assert valid is False
    assert reason
