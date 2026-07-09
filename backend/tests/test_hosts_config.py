# dashboard/tests/test_hosts_config.py
from agentjudge.store.hosts import HostRegistry

def _reg(tmp_path):
    r = HostRegistry(tmp_path / "hosts.json")
    r.load()
    return r

def test_update_renames_and_persists(tmp_path):
    r = _reg(tmp_path)
    h = r.add("prod-01", "1.2.3.4:9000", "tok")
    out = r.update(h["id"], {"name": "测试机-广州", "address": "5.6.7.8:9000"})
    assert out["name"] == "测试机-广州" and out["address"] == "5.6.7.8:9000"
    # reloaded from disk keeps it
    r2 = HostRegistry(tmp_path / "hosts.json"); r2.load()
    assert r2.get(h["id"])["name"] == "测试机-广州"

def test_update_ignores_unknown_keys_and_missing_host(tmp_path):
    r = _reg(tmp_path)
    h = r.add("a", "h:1", "")
    out = r.update(h["id"], {"id": "hacked", "bogus": 1, "enabled": False})
    assert out["id"] == h["id"] and out["enabled"] is False and "bogus" not in out
    assert r.update("nope", {"name": "x"}) is None

def test_host_config_roundtrip(tmp_path):
    r = _reg(tmp_path)
    h = r.add("a", "h:1", "")
    assert r.host_config(h["id"]) == {}
    r.set_host_config(h["id"], {"policy": {"maxAutoAllowSeverity": "low"}})
    assert r.host_config(h["id"]) == {"policy": {"maxAutoAllowSeverity": "low"}}
    r.set_host_config(h["id"], {})         # empty clears it
    assert "config" not in r.get(h["id"])

def test_set_host_config_unknown_host_and_no_aliasing(tmp_path):
    r = _reg(tmp_path)
    assert r.set_host_config("nope", {"policy": {}}) is None
    h = r.add("a", "h:1", "")
    override = {"policy": {"maxAutoAllowSeverity": "low"}}
    r.set_host_config(h["id"], override)
    override["policy"]["maxAutoAllowSeverity"] = "critical"   # mutate caller's copy
    assert r.host_config(h["id"])["policy"]["maxAutoAllowSeverity"] == "low"   # store unaffected
