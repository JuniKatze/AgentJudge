import asyncio
import json
from datetime import datetime, timezone

import pytest

from audit.store import AuditStore
from store.pg import get_pool


async def _mk():
    s = AuditStore()
    await s.init()
    return s


async def _rec(s, i, action="allow", by="watcher", rule=None, ts="2026-06-26T10:00:00Z"):
    await s.record({
        "session_id": "sess", "host_id": "h", "host_name": "host", "ts": ts,
        "tool_name": f"t{i}", "args": "x", "rule_hit": rule, "watcher_decision": by,
        "severity": "low", "confidence": 0.5, "watcher_reason": "r",
        "watcher_reasoning": "", "final_action": action, "final_reason": "fr", "decided_by": by,
    })


async def test_hmac_chain_verifies():
    s = await _mk()
    for i in range(3):
        await _rec(s, i)
    v = await s.verify_integrity()
    assert v["ok"] is True and v["verified"] == 3 and v["brokenAt"] is None


async def test_hmac_detects_tamper():
    s = await _mk()
    for i in range(3):
        await _rec(s, i)
    # Tamper with the 2nd row directly in the DB (bypassing record()).
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("UPDATE tool_calls SET final_action='deny' WHERE id=2")
    v = await s.verify_integrity()
    assert v["ok"] is False and v["brokenAt"] == 2


async def test_all_hmac_wiped_fails():
    """整链 HMAC 被清空时必须判失败，不能把缺失完整性证据当作可接受前缀。"""
    s = await _mk()
    for i in range(3):
        await _rec(s, i)
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("UPDATE tool_calls SET hmac=NULL")
    v = await s.verify_integrity()
    assert v["ok"] is False and v["verified"] == 0


async def test_tail_truncation_detected():
    """删掉尾部行后，即使剩余前缀合法，锚点 count/tip 不一致也必须失败。"""
    s = await _mk()
    for i in range(4):
        await _rec(s, i)
    # 删掉最近 2 行(模拟抹掉恶意记录)
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM tool_calls WHERE id IN (3,4)")
    v = await s.verify_integrity()
    assert v["ok"] is False and "anchor" in (v.get("reason") or "")


async def test_tip_anchor_forgery_detected():
    """没有密钥时无法伪造有效的 sidecar MAC，锚点篡改必须被发现。"""
    s = await _mk()
    for i in range(3):
        await _rec(s, i)
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE audit_tips SET mac='forged', count=1, tip='deadbeef' WHERE session_id='sess'"
        )
    v = await s.verify_integrity()
    assert v["ok"] is False


async def test_missing_database_tip_detected():
    s = await _mk()
    await _rec(s, 0)
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM audit_tips WHERE session_id='sess'")
    result = await s.verify_integrity()
    assert result["ok"] is False
    assert "missing" in result["reason"]


async def test_external_anchor_detects_whole_session_deletion(tmp_path, monkeypatch):
    anchor = tmp_path / "audit-anchor.jsonl"
    monkeypatch.setenv("AGENTJUDGE_AUDIT_ANCHOR_FILE", str(anchor))
    s = await _mk()
    await _rec(s, 0)
    assert (await s.verify_integrity())["ok"] is True

    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM tool_calls WHERE session_id='sess'")
        await conn.execute("DELETE FROM audit_tips WHERE session_id='sess'")
        await conn.execute("DELETE FROM sessions WHERE session_id='sess'")
    result = await s.verify_integrity()
    assert result["ok"] is False
    assert "externally anchored" in result["reason"]


async def test_external_anchor_tamper_detected(tmp_path, monkeypatch):
    anchor = tmp_path / "audit-anchor.jsonl"
    monkeypatch.setenv("AGENTJUDGE_AUDIT_ANCHOR_FILE", str(anchor))
    s = await _mk()
    await _rec(s, 0)
    data = anchor.read_bytes()
    anchor.write_bytes(data.replace(b'"count":1', b'"count":9'))
    result = await s.verify_integrity()
    assert result["ok"] is False
    assert "MAC mismatch" in result["reason"]


async def test_external_anchor_failure_rolls_back_audit_row(tmp_path, monkeypatch):
    anchor = tmp_path / "audit-anchor.jsonl"
    monkeypatch.setenv("AGENTJUDGE_AUDIT_ANCHOR_FILE", str(anchor))
    s = await _mk()

    async def fail_append(_payload):
        raise OSError("anchor unavailable")

    monkeypatch.setattr(s, "_append_anchor", fail_append)
    try:
        await _rec(s, 0)
    except OSError as exc:
        assert "anchor unavailable" in str(exc)
    else:
        raise AssertionError("anchor failure must fail the audit write")

    pool = await get_pool()
    async with pool.acquire() as conn:
        assert await conn.fetchval("SELECT COUNT(*) FROM tool_calls") == 0
        assert await conn.fetchval("SELECT COUNT(*) FROM audit_tips") == 0


async def test_retention_requires_anchor_and_leaves_verified_tombstone(tmp_path, monkeypatch):
    # 锚点是启动强制前提（conftest 已注入测试锚点）：未配置且未显式豁免时
    # init 即拒绝，杜绝"无锚点悄悄运行"的部署形态。
    monkeypatch.delenv("AGENTJUDGE_AUDIT_ANCHOR_FILE", raising=False)
    monkeypatch.delenv("AGENTJUDGE_AUDIT_ANCHOR_OPTIONAL", raising=False)
    with pytest.raises(RuntimeError, match="audit anchor is required"):
        await _mk()
    # 豁免开关允许无锚点启动，但保留清理仍然被拒（既有防线不变）。
    monkeypatch.setenv("AGENTJUDGE_AUDIT_ANCHOR_OPTIONAL", "1")
    plain = await _mk()
    try:
        await plain.purge_before(datetime.now(timezone.utc), "admin")
    except RuntimeError as exc:
        assert "ANCHOR_FILE" in str(exc)
    else:
        raise AssertionError("retention without an external anchor must fail")

    anchor = tmp_path / "audit-anchor.jsonl"
    monkeypatch.setenv("AGENTJUDGE_AUDIT_ANCHOR_FILE", str(anchor))
    s = await _mk()
    await _rec(s, 0, ts="2020-01-01T00:00:00Z")
    result = await s.purge_before(datetime.now(timezone.utc), "admin#1")
    assert result["purgedSessions"] == 1
    assert (await s.verify_integrity())["ok"] is True
    assert b"retention_tombstone" in anchor.read_bytes()


async def test_v2_chain_detects_metadata_tamper():
    s = await _mk()
    await s.record({
        "session_id": "sess", "host_id": "h", "tool_call_id": "call-1",
        "ts": "2026-06-26T10:00:00Z", "tool_name": "bash", "args": "ls",
        "final_action": "allow", "decided_by": "watcher",
        "group_id": "prod", "config_version": "8:3",
        "rule_versions": ["r1:2"],
    })
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("UPDATE tool_calls SET config_version='forged' WHERE id=1")
    result = await s.verify_integrity()
    assert result["ok"] is False and result["brokenAt"] == 1


async def test_concurrent_session_appends_have_unique_contiguous_sequence():
    s = await _mk()
    await asyncio.gather(*(
        s.record({
            "session_id": "parallel", "host_id": "h",
            "tool_call_id": f"parallel-{i}", "ts": f"t{i}",
            "tool_name": "bash", "args": "ls", "final_action": "allow",
            "decided_by": "watcher",
        })
        for i in range(20)
    ))
    pool = await get_pool()
    async with pool.acquire() as conn:
        seqs = await conn.fetch(
            "SELECT session_seq FROM tool_calls WHERE session_id='parallel' ORDER BY session_seq"
        )
    assert [row["session_seq"] for row in seqs] == list(range(1, 21))
    assert (await s.verify_integrity())["ok"] is True


async def test_rule_hits_counts():
    s = await _mk()
    await _rec(s, 0, rule="etc-shadow")
    await _rec(s, 1, rule="etc-shadow")
    await _rec(s, 2, rule=None)
    hits = {h["rule_id"]: h["count"] for h in await s.rule_hits()}
    assert hits.get("etc-shadow") == 2


async def test_timeseries_buckets():
    s = await _mk()
    await _rec(s, 0, action="deny", by="rules", rule="x")
    await _rec(s, 1, action="allow", by="watcher")
    ts = await s.timeseries()
    assert ts and ts[-1]["total"] == 2 and ts[-1]["by_rules"] == 1 and ts[-1]["denied"] == 1


async def test_alert_recording():
    s = await _mk()
    await s.note_alert("sess", "h", "host", "llm_input", "hidden_ascii", "ignore rules", "2026-06-26T10:00:00Z")
    rows = await s.alerts()
    assert len(rows) == 1 and rows[0]["kind"] == "hidden_ascii" and rows[0]["detail"] == "ignore rules"
