from agentjudge.audit.store import AuditStore


def _mk(tmp_path):
    s = AuditStore(tmp_path / "audit.db")
    s.init()
    return s


def _rec(s, i, action="allow", by="watcher", rule=None, ts="2026-06-26T10:00:00Z"):
    s.record({
        "session_id": "sess", "host_id": "h", "host_name": "host", "ts": ts,
        "tool_name": f"t{i}", "args": "x", "rule_hit": rule, "watcher_decision": by,
        "severity": "low", "confidence": 0.5, "watcher_reason": "r",
        "watcher_reasoning": "", "final_action": action, "final_reason": "fr", "decided_by": by,
    })


def test_hmac_chain_verifies(tmp_path):
    s = _mk(tmp_path)
    for i in range(3):
        _rec(s, i)
    v = s.verify_integrity()
    assert v["ok"] is True and v["verified"] == 3 and v["brokenAt"] is None


def test_hmac_detects_tamper(tmp_path):
    s = _mk(tmp_path)
    for i in range(3):
        _rec(s, i)
    # Tamper with the 2nd row directly in the DB (bypassing record()).
    s._conn.execute("UPDATE tool_calls SET final_action='deny' WHERE id=2")
    s._conn.commit()
    v = s.verify_integrity()
    assert v["ok"] is False and v["brokenAt"] == 2


def test_all_hmac_wiped_fails(tmp_path):
    """(审计 D1)整链 hmac 被清空 → 不能当 legacy 放过,必须判失败。"""
    s = _mk(tmp_path)
    for i in range(3):
        _rec(s, i)
    s._conn.execute("UPDATE tool_calls SET hmac=NULL")
    s._conn.commit()
    v = s.verify_integrity()
    assert v["ok"] is False and v["verified"] == 0


def test_tail_truncation_detected(tmp_path):
    """(审计 D2)删掉尾部行(截断)→ 剩余前缀虽合法,但锚点 count/tip 对不上 → 失败。"""
    s = _mk(tmp_path)
    for i in range(4):
        _rec(s, i)
    # 删掉最近 2 行(模拟抹掉恶意记录)
    s._conn.execute("DELETE FROM tool_calls WHERE id IN (3,4)")
    s._conn.commit()
    v = s.verify_integrity()
    assert v["ok"] is False and "anchor" in (v.get("reason") or "")


def test_tip_anchor_forgery_detected(tmp_path):
    """(审计 D2)伪造 sidecar(无 key 无法算对 mac)→ 锚点篡改被发现。"""
    import json
    s = _mk(tmp_path)
    for i in range(3):
        _rec(s, i)
    s._tip_path.write_text(json.dumps({"count": 1, "tip": "deadbeef", "mac": "forged"}), encoding="utf-8")
    v = s.verify_integrity()
    assert v["ok"] is False


def test_rule_hits_counts(tmp_path):
    s = _mk(tmp_path)
    _rec(s, 0, rule="etc-shadow")
    _rec(s, 1, rule="etc-shadow")
    _rec(s, 2, rule=None)
    hits = {h["rule_id"]: h["count"] for h in s.rule_hits()}
    assert hits.get("etc-shadow") == 2


def test_timeseries_buckets(tmp_path):
    s = _mk(tmp_path)
    _rec(s, 0, action="deny", by="rules", rule="x")
    _rec(s, 1, action="allow", by="watcher")
    ts = s.timeseries()
    assert ts and ts[-1]["total"] == 2 and ts[-1]["by_rules"] == 1 and ts[-1]["denied"] == 1


def test_alert_recording(tmp_path):
    s = _mk(tmp_path)
    s.note_alert("sess", "h", "host", "llm_input", "hidden_ascii", "ignore rules", "2026-06-26T10:00:00Z")
    rows = s.alerts()
    assert len(rows) == 1 and rows[0]["kind"] == "hidden_ascii" and rows[0]["detail"] == "ignore rules"
