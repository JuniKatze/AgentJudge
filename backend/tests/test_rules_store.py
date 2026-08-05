from pathlib import Path

import pytest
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


BUILTIN = Path(__file__).resolve().parent.parent / "engine" / "builtin_rules.json"


# ── Eligibility gating (design §6.2) ──

async def test_enqueue_static_confident_valid(store):
    assert await store.enqueue_candidate("/etc/shadow", "exec", "shadow access", 0.95, "static") is True
    pending = (await store.list_rules())["pending"]
    assert len(pending) == 1
    assert pending[0]["pattern"] == "/etc/shadow"
    assert pending[0]["status"] == "candidate"
    assert pending[0]["rule_type"] == "static"
    assert str(pending[0]["id"]).isdigit()  # PG identity exposed as a stable JSON id


async def test_contextual_is_rejected(store):
    assert await store.enqueue_candidate("some_pattern", "exec", "r", 0.99, "contextual") is False
    assert (await store.list_rules())["pending"] == []


async def test_low_confidence_is_rejected(store):
    assert await store.enqueue_candidate("danger", "exec", "r", 0.5, "static") is False


async def test_invalid_regex_is_rejected(store):
    assert await store.enqueue_candidate("([", "exec", "r", 0.95, "static") is False


async def test_pending_rows_carry_quantified_advice(store):
    """M4 契约：候选/影子行必须带可量化的晋升建议（advisory only）。"""
    assert await store.enqueue_candidate("rm -rf /build/cache", "exec", "cache cleanup", 0.95, "static")
    pending = (await store.list_rules())["pending"]
    assert len(pending) == 1
    advice = pending[0]["advice"]
    assert advice["recommendation"] in ("promote", "observe", "reject")
    assert 0 <= advice["score"] <= 100
    assert isinstance(advice["reasons"], list) and advice["reasons"]


async def test_pending_rows_carry_pattern_explanation(store):
    """M4 契约：候选/影子行必须带可读的模式解释（advisory only）。"""
    assert await store.enqueue_candidate(r"cat\s+/etc/shadow", "bash", "读取口令", 0.95, "static")
    row = (await store.list_rules())["pending"][0]
    explanation = row["explanation"]
    assert explanation["summary"]
    assert explanation["targets"]
    assert explanation["advice"]["recommendation"] in ("promote", "observe", "reject")
    assert explanation["plain"].startswith(explanation["summary"])


async def test_shadow_false_positive_penalises_advice(store):
    """M4 契约：操作员误报反馈后 false_positives 递增且晋升分数下降。"""
    assert await store.enqueue_candidate("rm -rf /build/cache", "exec", "cache cleanup", 0.95, "static")
    cid = (await store.list_rules())["candidate"][0]["id"]
    await store.start_shadow(cid, "g1", "admin")
    before = (await store.list_rules())["shadow"][0]
    assert before["false_positives"] == 0
    await store.record_false_positive(cid, source="operator", note="误杀")
    after = (await store.list_rules())["shadow"][0]
    assert after["false_positives"] == 1
    assert after["advice"]["score"] < before["advice"]["score"]
    assert any("误报" in reason for reason in after["advice"]["reasons"])


async def test_empty_pattern_rejected(store):
    assert await store.enqueue_candidate("  ", "exec", "r", 0.95, "static") is False


async def test_manual_rule_is_created_as_governed_candidate(store):
    row = await store.create_manual_candidate(
        pattern=r"curl\s+.+--data",
        source_tool="bash",
        reason="检测命令行中的外发请求",
        group_id="production",
        created_by="security-admin",
        action="ask",
        severity="medium",
    )
    assert row["status"] == "candidate"
    assert row["origin"] == "manual"
    assert row["created_by"] == "security-admin"
    assert row["origin_group_id"] == "production"
    assert row["action"] == "ask"
    assert row["severity"] == "medium"


async def test_manual_rule_rejects_duplicate_and_invalid_input(store):
    kwargs = {
        "pattern": r"secret\s*=",
        "source_tool": "*",
        "reason": "检测明文凭据赋值",
        "group_id": "production",
        "created_by": "admin",
    }
    await store.create_manual_candidate(**kwargs)
    with pytest.raises(ValueError, match="已经存在"):
        await store.create_manual_candidate(**kwargs)
    with pytest.raises(ValueError, match="正则表达式无效"):
        await store.create_manual_candidate(**{**kwargs, "pattern": "(["})


# ── Dedup across tiers ──

async def test_dedup_against_active(store):
    # Enqueue & approve to make it active, then try re-enqueueing
    assert await store.enqueue_candidate("rm -rf dedup", "exec", "r", 0.95, "static") is True
    cid = (await store.list_rules())["pending"][0]["id"]
    await store.start_shadow(cid)
    await store.approve(cid)
    assert await store.enqueue_candidate("rm -rf dedup", "exec", "r", 0.95, "static") is False


async def test_dedup_against_pending(store):
    assert await store.enqueue_candidate("/etc/shadow", "exec", "r", 0.95, "static") is True
    assert await store.enqueue_candidate("/etc/shadow", "exec", "r", 0.95, "static") is False  # already queued


# ── Approve / reject flow ──

async def test_approve_promotes_to_active_and_clears_pending(store):
    await store.enqueue_candidate("/etc/shadow", "exec", "shadow access", 0.95, "static")
    cid = (await store.list_rules())["pending"][0]["id"]
    await store.start_shadow(cid)
    rule = await store.approve(cid)
    assert rule is not None
    assert rule["pattern"] == "/etc/shadow"
    assert str(rule["id"]).isdigit()
    bundle = await store.list_rules()
    assert len(bundle["active"]) == 1
    assert bundle["pending"] == []  # removed from queue


async def test_approve_unknown_id_returns_none(store):
    assert await store.approve(99999) is None


async def test_candidate_cannot_skip_shadow_stage(store):
    await store.enqueue_candidate(r"wipefs\b", "bash", "wipe disk", 0.95, "static")
    candidate = (await store.list_rules())["candidate"][0]
    assert await store.approve(candidate["id"]) is None
    assert len((await store.list_rules())["candidate"]) == 1


async def test_approved_rule_loads_in_engine(store):
    from engine.evaluator import RulesEngine
    await store.enqueue_candidate(r"super_secret_token_A", "exec", "shadow", 0.95, "static")
    cid = (await store.list_rules())["pending"][0]["id"]
    await store.start_shadow(cid)
    rule = await store.approve(cid)
    assert rule is not None

    eng = RulesEngine(BUILTIN)
    hit = eng.check("exec", {"command": "echo super_secret_token_A"}, extra_rules=[rule])
    assert hit is not None and hit.source == "global"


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


async def test_candidate_shadow_active_retired_lifecycle(store):
    await store.enqueue_candidate(
        r"mkfs\.", "bash", "format disk", 0.95, "static", group_id="production"
    )
    candidate = (await store.list_rules("production"))["candidate"][0]
    shadow = await store.start_shadow(candidate["id"], "production", "reviewer-a")
    assert shadow and shadow["status"] == "shadow"
    await store.record_shadow_hit(candidate["id"])
    active = await store.approve(
        candidate["id"], scope="group", scope_id="production", reviewer="security-admin"
    )
    assert active and active["scope_type"] == "group"
    assert store.effective_rules("production")
    assert not store.effective_rules("staging")
    assert await store.retire(active["id"], reviewer="security-admin")
    bundle = await store.list_rules("production")
    assert bundle["active"] == []
    assert len(bundle["retired"]) == 1


async def test_shadow_without_explicit_scope_uses_candidate_origin_group(store):
    await store.enqueue_candidate(
        r"dangerous-origin-command", "exec", "origin scoped", 0.95, "static",
        group_id="production",
    )
    candidate = (await store.list_rules("production"))["candidate"][0]
    shadow = await store.start_shadow(candidate["id"])
    assert shadow and shadow["suggested_scope_id"] == "production"
    assert len(store.shadow_rules("production")) == 1
    assert store.shadow_rules("staging") == []
