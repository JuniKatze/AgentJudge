# dashboard/tests/test_resolve.py
from agentjudge.store.resolve import resolve_effective

GLOBAL = {
    "watcher": {"enabled": True, "model": "deepseek-chat", "concurrency": 5},
    "policy": {"maxAutoAllowSeverity": "low", "minAllowConfidence": 0.6},
    "dlp": {"enabled": True, "trustedHosts": ["api.github.com"]},
}

def test_empty_override_equals_global_sections():
    eff = resolve_effective(GLOBAL, {})
    assert eff["watcher"]["model"] == "deepseek-chat"
    assert eff["policy"]["maxAutoAllowSeverity"] == "low"
    assert eff["dlp"]["trustedHosts"] == ["api.github.com"]

def test_override_merges_per_field():
    eff = resolve_effective(GLOBAL, {"policy": {"maxAutoAllowSeverity": "critical"},
                                     "watcher": {"model": "deepseek-reasoner"}})
    assert eff["policy"]["maxAutoAllowSeverity"] == "critical"
    assert eff["policy"]["minAllowConfidence"] == 0.6          # untouched field inherited
    assert eff["watcher"]["model"] == "deepseek-reasoner"
    assert eff["watcher"]["concurrency"] == 5                  # inherited

def test_does_not_mutate_inputs():
    g = {"policy": {"a": 1}}
    resolve_effective(g, {"policy": {"a": 2}})
    assert g["policy"]["a"] == 1

def test_empty_override_returns_copies_not_refs():
    eff = resolve_effective(GLOBAL, {})
    assert eff["watcher"] is not GLOBAL["watcher"]
    assert eff["policy"] is not GLOBAL["policy"]
    assert eff["dlp"] is not GLOBAL["dlp"]

def test_none_override_inherits_global():
    eff = resolve_effective(GLOBAL, None)
    assert eff["policy"]["maxAutoAllowSeverity"] == "low"
    assert eff["watcher"]["model"] == "deepseek-chat"
