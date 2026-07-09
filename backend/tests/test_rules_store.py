import json

from agentjudge.rules.store import RulesStore


def make(tmp_path):
    builtin = tmp_path / "builtin.json"
    builtin.write_text(json.dumps([{"id": "b1", "pattern": "rm -rf /", "reason": "x"}]), encoding="utf-8")
    return RulesStore(builtin, tmp_path / "active.json", tmp_path / "pending.json")


# ── Eligibility gating (design §6.2) ──

def test_enqueue_static_confident_valid(tmp_path):
    s = make(tmp_path)
    assert s.enqueue_candidate("/etc/shadow", "exec", "shadow access", 0.95, "static") is True
    pending = s.list_rules()["pending"]
    assert len(pending) == 1
    assert pending[0]["pattern"] == "/etc/shadow"
    assert pending[0]["status"] == "pending"
    assert pending[0]["rule_type"] == "static"
    assert pending[0]["id"].startswith("cand-")


def test_contextual_is_rejected(tmp_path):
    s = make(tmp_path)
    assert s.enqueue_candidate("some_pattern", "exec", "r", 0.99, "contextual") is False
    assert s.list_rules()["pending"] == []


def test_low_confidence_is_rejected(tmp_path):
    s = make(tmp_path)
    assert s.enqueue_candidate("danger", "exec", "r", 0.5, "static") is False


def test_invalid_regex_is_rejected(tmp_path):
    s = make(tmp_path)
    assert s.enqueue_candidate("([", "exec", "r", 0.95, "static") is False


def test_empty_pattern_rejected(tmp_path):
    s = make(tmp_path)
    assert s.enqueue_candidate("  ", "exec", "r", 0.95, "static") is False


# ── Dedup across tiers ──

def test_dedup_against_builtin(tmp_path):
    s = make(tmp_path)
    assert s.enqueue_candidate("rm -rf /", "exec", "r", 0.95, "static") is False  # already builtin


def test_dedup_against_pending(tmp_path):
    s = make(tmp_path)
    assert s.enqueue_candidate("/etc/shadow", "exec", "r", 0.95, "static") is True
    assert s.enqueue_candidate("/etc/shadow", "exec", "r", 0.95, "static") is False  # already queued


# ── Approve / reject flow ──

def test_approve_promotes_to_active_and_clears_pending(tmp_path):
    s = make(tmp_path)
    s.enqueue_candidate("/etc/shadow", "exec", "shadow access", 0.95, "static")
    cid = s.list_rules()["pending"][0]["id"]
    rule = s.approve(cid)
    assert rule is not None
    assert rule["pattern"] == "/etc/shadow"
    assert rule["id"].startswith("learned-")
    bundle = s.list_rules()
    assert len(bundle["active"]) == 1
    assert bundle["pending"] == []  # removed from queue


def test_approve_unknown_id_returns_none(tmp_path):
    s = make(tmp_path)
    assert s.approve("cand-nope") is None


def test_approved_rule_loads_in_engine(tmp_path):
    # The promoted active.json must be enforceable by the RulesEngine.
    from agentjudge.engine.rules import RulesEngine
    s = make(tmp_path)
    s.enqueue_candidate("/etc/shadow", "exec", "shadow", 0.95, "static")
    s.approve(s.list_rules()["pending"][0]["id"])
    eng = RulesEngine(tmp_path / "builtin.json", tmp_path / "active.json")
    hit = eng.check("exec", {"command": "cat /etc/shadow"})
    assert hit is not None and hit.source == "active"


def test_reject_removes_candidate(tmp_path):
    s = make(tmp_path)
    s.enqueue_candidate("/etc/shadow", "exec", "r", 0.95, "static")
    cid = s.list_rules()["pending"][0]["id"]
    assert s.reject(cid) is True
    assert s.list_rules()["pending"] == []


def test_reject_unknown_returns_false(tmp_path):
    assert make(tmp_path).reject("cand-nope") is False


def test_list_rules_reads_all_tiers(tmp_path):
    s = make(tmp_path)
    b = s.list_rules()
    assert len(b["builtin"]) == 1
    assert b["active"] == [] and b["pending"] == []
