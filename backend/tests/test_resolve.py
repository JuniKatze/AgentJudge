# dashboard/tests/test_resolve.py
from agentjudge.store.store_pg import resolve_effective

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


# ── Three-tier merge tests ──

GROUP = {
    "watcher": {"model": "deepseek-v4-flash", "timeout": 45},
    "policy": {"maxAutoAllowSeverity": "medium"},
}

HOST = {
    "watcher": {"concurrency": 10},
    "dlp": {"enabled": False},
}


def test_three_tier_group_override_global():
    eff = resolve_effective(GLOBAL, GROUP)
    # Group overrides global
    assert eff["watcher"]["model"] == "deepseek-v4-flash"
    assert eff["policy"]["maxAutoAllowSeverity"] == "medium"
    # Global fields still inherited
    assert eff["watcher"]["enabled"] is True
    assert eff["policy"]["minAllowConfidence"] == 0.6
    # Group-only fields present
    assert eff["watcher"]["timeout"] == 45


def test_three_tier_host_beats_group():
    eff = resolve_effective(GLOBAL, GROUP, HOST)
    # Host beats group
    assert eff["watcher"]["concurrency"] == 10
    # Group beats global
    assert eff["watcher"]["model"] == "deepseek-v4-flash"
    # Host beats all on dlp
    assert eff["dlp"]["enabled"] is False
    # Global inherited
    assert eff["policy"]["minAllowConfidence"] == 0.6


def test_three_tier_group_none_equals_two_tier():
    eff = resolve_effective(GLOBAL, None, HOST)
    assert eff["watcher"]["concurrency"] == 10
    assert eff["watcher"]["model"] == "deepseek-chat"  # from global
    assert eff["dlp"]["enabled"] is False


def test_three_tier_empty_group_equals_two_tier():
    eff = resolve_effective(GLOBAL, {}, HOST)
    assert eff["watcher"]["concurrency"] == 10
    assert eff["watcher"]["model"] == "deepseek-chat"  # from global

