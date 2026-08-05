"""审计持久化:tool_calls 表必须保留 review_priority 与 agent_trace,且纳入 HMAC(v3)。"""

from audit.store import AuditStore


async def test_record_persists_review_priority_and_agent_trace():
    store = AuditStore()
    await store.init()
    await store.record({
        "session_id": "s-rp", "host_id": "h", "ts": "2026-08-05T00:00:00+00:00",
        "tool_name": "bash", "args": "ls",
        "final_action": "allow", "final_reason": "ok", "decided_by": "watcher",
        "review_priority": "urgent",
        "agent_trace": [
            {"iteration": 1, "role": "tool_call", "content": "check_rules"},
            {"iteration": 2, "role": "verdict", "content": "allow"},
        ],
    })

    trace = (await store.trace("s-rp"))["trace"]
    calls = [entry for entry in trace if entry.get("kind") == "tool_call"]
    decisions = [entry for entry in trace if entry.get("kind") == "decision"]
    assert len(calls) == 1
    assert len(decisions) == 1
    payload = decisions[0]["payload"]
    assert payload["review_priority"] == "urgent"
    assert "check_rules" in str(payload["agent_trace"])
    assert "verdict" in str(payload["agent_trace"])

    # v3 行必须通过 HMAC 完整性校验。
    verify = await store.verify_integrity()
    assert verify["ok"] is True


async def test_record_defaults_empty_for_missing_fields():
    store = AuditStore()
    await store.init()
    await store.record({
        "session_id": "s-rp2", "host_id": "h", "ts": "2026-08-05T00:00:00+00:00",
        "tool_name": "bash", "args": "ls",
        "final_action": "deny", "final_reason": "x", "decided_by": "rules",
    })
    trace = (await store.trace("s-rp2"))["trace"]
    decision = [entry for entry in trace if entry.get("kind") == "decision"][0]
    assert decision["payload"].get("review_priority", "") == ""
    verify = await store.verify_integrity()
    assert verify["ok"] is True


async def test_confidence_float32_boundary_verifies():
    """M2: confidence 用 DOUBLE PRECISION 存储后,float64/float32 舍入边界不再产生假篡改。"""
    store = AuditStore()
    await store.init()
    await store.record({
        "session_id": "s-rp3", "host_id": "h", "ts": "2026-08-05T00:00:00+00:00",
        "tool_name": "bash", "args": "ls",
        "confidence": 0.1234565,
        "final_action": "allow", "final_reason": "ok", "decided_by": "watcher",
        "review_priority": "none",
    })
    verify = await store.verify_integrity()
    assert verify["ok"] is True
