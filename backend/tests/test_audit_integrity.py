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


async def test_verified_pre_anchor_history_requires_explicit_adoption(
    tmp_path, monkeypatch,
):
    anchor = tmp_path / "audit-anchor.jsonl"
    monkeypatch.setenv("AGENTJUDGE_AUDIT_ANCHOR_FILE", str(anchor))
    store = await _mk()
    await _rec(store, 0)
    # Model a deployment that has a valid database chain predating its first
    # independent anchor. Runtime verification must fail until an explicit,
    # provenance-preserving adoption is performed.
    anchor.write_bytes(b"")
    failed = await store.verify_integrity()
    assert failed["ok"] is False
    assert "external anchor missing" in failed["reason"]

    adopted = await store.adopt_unanchored_history("migration-test")
    assert adopted["adoptedSessions"] == 1
    assert adopted["integrity"]["ok"] is True
    assert b'"type":"adopted_tip"' in anchor.read_bytes()


async def test_tampered_database_history_cannot_be_adopted(tmp_path, monkeypatch):
    anchor = tmp_path / "audit-anchor.jsonl"
    monkeypatch.setenv("AGENTJUDGE_AUDIT_ANCHOR_FILE", str(anchor))
    store = await _mk()
    await _rec(store, 0)
    anchor.write_bytes(b"")
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("UPDATE tool_calls SET final_action='deny' WHERE id=1")
    with pytest.raises(RuntimeError, match="database audit chains are invalid"):
        await store.adopt_unanchored_history("migration-test")
    assert anchor.read_bytes() == b""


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
    monkeypatch.delenv("AGENTJUDGE_AUDIT_ANCHOR_FILE", raising=False)
    with pytest.raises(RuntimeError, match="audit anchor is required"):
        await _mk()
    # 退役变量不能重新打开无锚点运行旁路。
    monkeypatch.setenv("AGENTJUDGE_AUDIT_ANCHOR_OPTIONAL", "1")
    with pytest.raises(RuntimeError, match="audit anchor is required"):
        await _mk()

    anchor = tmp_path / "audit-anchor.jsonl"
    monkeypatch.setenv("AGENTJUDGE_AUDIT_ANCHOR_FILE", str(anchor))
    s = await _mk()
    await _rec(s, 0, ts="2020-01-01T00:00:00Z")
    result = await s.purge_before(datetime.now(timezone.utc), "admin#1")
    assert result["purgedSessions"] == 1
    assert (await s.verify_integrity())["ok"] is True
    assert b"retention_tombstone" in anchor.read_bytes()


async def test_anchor_path_must_be_absolute_available_and_regular(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTJUDGE_AUDIT_ANCHOR_FILE", "relative-anchor")
    with pytest.raises(RuntimeError, match="absolute path"):
        await _mk()

    monkeypatch.setenv(
        "AGENTJUDGE_AUDIT_ANCHOR_FILE",
        str(tmp_path / "missing-parent" / "anchor"),
    )
    with pytest.raises(RuntimeError, match="parent does not exist"):
        await _mk()

    directory = tmp_path / "anchor-directory"
    directory.mkdir()
    monkeypatch.setenv("AGENTJUDGE_AUDIT_ANCHOR_FILE", str(directory))
    with pytest.raises(RuntimeError, match="readable/writable|regular file"):
        await _mk()


async def test_corrupt_anchor_rejects_initialization(tmp_path, monkeypatch):
    anchor = tmp_path / "audit-anchor.jsonl"
    anchor.write_text("not-json\n", encoding="utf-8")
    monkeypatch.setenv("AGENTJUDGE_AUDIT_ANCHOR_FILE", str(anchor))
    with pytest.raises(RuntimeError, match="invalid JSON"):
        await _mk()


async def test_deleted_anchor_breaks_integrity_and_future_audit_writes(
    tmp_path, monkeypatch,
):
    anchor = tmp_path / "audit-anchor.jsonl"
    monkeypatch.setenv("AGENTJUDGE_AUDIT_ANCHOR_FILE", str(anchor))
    store = await _mk()
    await _rec(store, 0)
    anchor.unlink()
    result = await store.verify_integrity()
    assert result["ok"] is False
    assert "unavailable" in result["reason"]
    with pytest.raises(OSError):
        await _rec(store, 1)

    pool = await get_pool()
    async with pool.acquire() as conn:
        assert await conn.fetchval("SELECT COUNT(*) FROM tool_calls") == 1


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


async def test_independent_store_instances_share_anchor_write_coordination():
    """Replica-local asyncio locks are insufficient; PostgreSQL orders both."""
    first, second = await _mk(), await _mk()
    await asyncio.gather(*(
        (first if i % 2 else second).record({
            "session_id": f"replica-session-{i % 3}",
            "host_id": "h", "tool_call_id": f"replica-{i}", "ts": f"t{i}",
            "tool_name": "bash", "args": "ls", "final_action": "allow",
            "decided_by": "watcher",
        })
        for i in range(24)
    ))
    result = await first.verify_integrity()
    assert result["ok"] is True
    assert result["verified"] == 24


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
    result = await s.alerts()
    rows = result["alerts"]
    assert result["total"] == 1
    assert len(rows) == 1 and rows[0]["kind"] == "hidden_ascii" and rows[0]["detail"] == "ignore rules"
