from agentjudge.rules.store import RulesStore
from agentjudge.store.hosts import HostRegistry

def _store(tmp_path):
    b = tmp_path / "builtin.json"; b.write_text("[]", encoding="utf-8")
    return RulesStore(b, tmp_path / "active.json", tmp_path / "pending.json")

def test_candidate_carries_host_id(tmp_path):
    s = _store(tmp_path)
    assert s.enqueue_candidate(r"mkfs\.", "bash", "format", 0.95, "static", host_id="h1")
    cand = s.list_rules()["pending"][0]
    assert cand["host_id"] == "h1"

def test_approve_to_host_writes_added(tmp_path):
    s = _store(tmp_path)
    reg = HostRegistry(tmp_path / "hosts.json"); reg.load()
    h = reg.add("A", "x:1", "");
    # re-tag candidate to this host id
    s.enqueue_candidate(r"mkfs\.", "bash", "format", 0.95, "static", host_id=h["id"])
    cid = s.list_rules()["pending"][0]["id"]
    out = s.approve(cid, target="host", registry=reg)
    assert out["scope"] == "host"
    added = reg.host_config(h["id"])["rules"]["added"]
    assert added and added[0]["pattern"] == r"mkfs\."
    assert s.list_rules()["pending"] == []          # consumed

def test_approve_global_still_writes_active(tmp_path):
    s = _store(tmp_path)
    s.enqueue_candidate(r"mkfs\.", "bash", "format", 0.95, "static", host_id="h1")
    cid = s.list_rules()["pending"][0]["id"]
    out = s.approve(cid, target="global")
    assert out["scope"] == "global"
    assert s.list_rules()["active"][0]["pattern"] == r"mkfs\."
