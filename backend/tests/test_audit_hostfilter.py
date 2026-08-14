from audit.store import AuditStore


async def _rec(s, host, action="allow"):
    await s.record({"session_id": "x", "host_id": host, "host_name": host, "ts": "2026-06-26T10:00:00Z",
              "tool_name": "t", "args": "a", "rule_hit": None, "watcher_decision": "watcher",
              "severity": "low", "confidence": 0.5, "watcher_reason": "r", "watcher_reasoning": "",
              "final_action": action, "final_reason": "fr", "decided_by": "watcher"})


async def test_stats_filtered_by_host():
    s = AuditStore(); await s.init()
    await _rec(s, "A"); await _rec(s, "A", "deny"); await _rec(s, "B")
    assert (await s.stats())["total"] == 3
    assert (await s.stats(host_id="A"))["total"] == 2
    assert (await s.stats(host_id="B"))["total"] == 1
    assert (await s.stats())["sessions"] == 1
    assert (await s.stats(host_id="A"))["sessions"] == 1


async def test_rule_hits_filtered_by_host():
    s = AuditStore(); await s.init()
    # insert rule hits for two hosts
    await s.record({"session_id": "x", "host_id": "A", "host_name": "A", "ts": "2026-06-26T10:00:00Z",
              "tool_name": "t", "args": "a", "rule_hit": "r1", "watcher_decision": "watcher",
              "severity": "low", "confidence": 0.5, "watcher_reason": "r", "watcher_reasoning": "",
              "final_action": "allow", "final_reason": "fr", "decided_by": "watcher"})
    await s.record({"session_id": "x", "host_id": "B", "host_name": "B", "ts": "2026-06-26T10:00:00Z",
              "tool_name": "t", "args": "a", "rule_hit": "r2", "watcher_decision": "watcher",
              "severity": "low", "confidence": 0.5, "watcher_reason": "r", "watcher_reasoning": "",
              "final_action": "allow", "final_reason": "fr", "decided_by": "watcher"})
    hits_a = {h["rule_id"]: h["count"] for h in await s.rule_hits(host_id="A")}
    assert hits_a.get("r1") == 1 and hits_a.get("r2") is None


async def test_timeseries_filtered_by_host():
    s = AuditStore(); await s.init()
    await _rec(s, "A"); await _rec(s, "A"); await _rec(s, "B")
    ts_a = await s.timeseries(host_id="A")
    assert ts_a and ts_a[-1]["total"] == 2
    ts_b = await s.timeseries(host_id="B")
    assert ts_b and ts_b[-1]["total"] == 1


async def test_alerts_filtered_by_host():
    s = AuditStore(); await s.init()
    await s.note_alert("sess", "A", "hostA", "src", "kind", "detail A", "2026-06-26T10:00:00Z")
    await s.note_alert("sess", "B", "hostB", "src", "kind", "detail B", "2026-06-26T10:00:00Z")
    all_alerts = await s.alerts()
    assert all_alerts["total"] == 2 and len(all_alerts["alerts"]) == 2
    alerts_a = await s.alerts(host_id="A")
    assert alerts_a["total"] == 1 and len(alerts_a["alerts"]) == 1 and alerts_a["alerts"][0]["host_id"] == "A"
