import json
from pathlib import Path

import pytest
from agentjudge.rules.store import RulesStore
from agentjudge.store.pg import get_pool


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


BUILTIN = Path(__file__).resolve().parent.parent / "agentjudge" / "engine" / "builtin_rules.json"


# ── Eligibility gating (design §6.2) ──

async def test_enqueue_static_confident_valid(store):
    assert await store.enqueue_candidate("/etc/shadow", "exec", "shadow access", 0.95, "static") is True
    pending = (await store.list_rules())["pending"]
    assert len(pending) == 1
    assert pending[0]["pattern"] == "/etc/shadow"
    assert pending[0]["status"] == "pending"
    assert pending[0]["rule_type"] == "static"
    assert isinstance(pending[0]["id"], int)  # PG serial id


async def test_contextual_is_rejected(store):
    assert await store.enqueue_candidate("some_pattern", "exec", "r", 0.99, "contextual") is False
    assert (await store.list_rules())["pending"] == []


async def test_low_confidence_is_rejected(store):
    assert await store.enqueue_candidate("danger", "exec", "r", 0.5, "static") is False


async def test_invalid_regex_is_rejected(store):
    assert await store.enqueue_candidate("([", "exec", "r", 0.95, "static") is False


async def test_empty_pattern_rejected(store):
    assert await store.enqueue_candidate("  ", "exec", "r", 0.95, "static") is False


# ── Dedup across tiers ──

async def test_dedup_against_active(store):
    # Enqueue & approve to make it active, then try re-enqueueing
    assert await store.enqueue_candidate("rm -rf dedup", "exec", "r", 0.95, "static") is True
    cid = (await store.list_rules())["pending"][0]["id"]
    await store.approve(cid)
    assert await store.enqueue_candidate("rm -rf dedup", "exec", "r", 0.95, "static") is False


async def test_dedup_against_pending(store):
    assert await store.enqueue_candidate("/etc/shadow", "exec", "r", 0.95, "static") is True
    assert await store.enqueue_candidate("/etc/shadow", "exec", "r", 0.95, "static") is False  # already queued


# ── Approve / reject flow ──

async def test_approve_promotes_to_active_and_clears_pending(store):
    await store.enqueue_candidate("/etc/shadow", "exec", "shadow access", 0.95, "static")
    cid = (await store.list_rules())["pending"][0]["id"]
    rule = await store.approve(cid)
    assert rule is not None
    assert rule["pattern"] == "/etc/shadow"
    assert isinstance(rule["id"], int)
    bundle = await store.list_rules()
    assert len(bundle["active"]) == 1
    assert bundle["pending"] == []  # removed from queue


async def test_approve_unknown_id_returns_none(store):
    assert await store.approve(99999) is None


async def test_approved_rule_loads_in_engine(store, tmp_path):
    from agentjudge.engine.rules import RulesEngine
    await store.enqueue_candidate(r"super_secret_token_A", "exec", "shadow", 0.95, "static")
    cid = (await store.list_rules())["pending"][0]["id"]
    rule = await store.approve(cid)
    assert rule is not None

    active_file = tmp_path / "active.json"
    active_file.write_text(json.dumps([{
        "id": str(rule["id"]), "pattern": rule["pattern"], "reason": rule.get("reason", ""),
    }]), encoding="utf-8")
    eng = RulesEngine(BUILTIN, active_file)
    hit = eng.check("exec", {"command": "echo super_secret_token_A"})
    assert hit is not None and hit.source == "active"


async def test_reject_removes_candidate(store):
    await store.enqueue_candidate("/etc/shadow", "exec", "r", 0.95, "static")
    cid = (await store.list_rules())["pending"][0]["id"]
    assert await store.reject(cid) is True
    assert (await store.list_rules())["pending"] == []


async def test_reject_unknown_returns_false(store):
    assert await store.reject(99999) is False


async def test_list_rules_reads_all_tiers(store):
    b = await store.list_rules()
    assert b["active"] == [] and b["pending"] == []
