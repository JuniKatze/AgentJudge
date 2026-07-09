import json

from agentjudge.rules.store import RulesStore


def make(tmp_path):
    builtin = tmp_path / "builtin.json"
    builtin.write_text(json.dumps([{"id": "b1", "pattern": "rm -rf /", "reason": "x"}]), encoding="utf-8")
    return RulesStore(builtin, tmp_path / "active.json", tmp_path / "pending.json")


def test_admission_conflicts_flags_overbroad_pattern():
    s = RulesStore.__new__(RulesStore)  # only need the pure method
    assert s.admission_conflicts(r"rm\s+-rf")          # matches "rm -rf ./build/cache"
    assert not s.admission_conflicts(r"wget\b[^|]*\|\s*python")  # precise → safe


def test_approve_blocks_overbroad_rule(tmp_path):
    s = make(tmp_path)
    s.enqueue_candidate(r"rm\s+-rf", "exec", "delete", 0.95, "static")
    cid = s.list_rules()["pending"][0]["id"]
    res = s.approve(cid)
    assert res is not None and res.get("blocked") is True
    assert res["conflicts"]
    # candidate stays in the queue (not promoted, not silently dropped)
    bundle = s.list_rules()
    assert bundle["active"] == []
    assert len(bundle["pending"]) == 1


def test_approve_allows_precise_rule(tmp_path):
    s = make(tmp_path)
    s.enqueue_candidate(r"wget\b[^|]*\|\s*python", "exec", "download to python", 0.95, "static")
    cid = s.list_rules()["pending"][0]["id"]
    res = s.approve(cid)
    assert res is not None and not res.get("blocked")
    assert res["pattern"] == r"wget\b[^|]*\|\s*python"
    assert len(s.list_rules()["active"]) == 1
