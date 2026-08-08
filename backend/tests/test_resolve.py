# backend/tests/test_resolve.py
from setting.service import resolve_effective

GLOBAL = {
    "watcher": {"enabled": True, "model": "deepseek-chat", "concurrency": 5},
    "policy": {"maxAutoAllowSeverity": "low", "minAllowConfidence": 0.6},
    "dlp": {"enabled": True, "trustedHosts": ["api.github.com"]},
}

def test_empty_group_equals_global_sections():
    eff = resolve_effective(GLOBAL, {})
    assert eff["watcher"]["model"] == "deepseek-chat"
    assert eff["policy"]["maxAutoAllowSeverity"] == "low"
    assert eff["dlp"]["trustedHosts"] == ["api.github.com"]

def test_group_merges_per_field():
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

def test_empty_group_returns_copies_not_refs():
    eff = resolve_effective(GLOBAL, {})
    assert eff["watcher"] is not GLOBAL["watcher"]
    assert eff["policy"] is not GLOBAL["policy"]
    assert eff["dlp"] is not GLOBAL["dlp"]

def test_none_group_inherits_global():
    eff = resolve_effective(GLOBAL, None)
    assert eff["policy"]["maxAutoAllowSeverity"] == "low"
    assert eff["watcher"]["model"] == "deepseek-chat"


# ── Two-tier merge tests ──

GROUP = {
    "watcher": {"model": "deepseek-v4-flash", "timeout": 45},
    "policy": {"maxAutoAllowSeverity": "medium"},
}

def test_group_overrides_global():
    eff = resolve_effective(GLOBAL, GROUP)
    # Group overrides global
    assert eff["watcher"]["model"] == "deepseek-v4-flash"
    assert eff["policy"]["maxAutoAllowSeverity"] == "medium"
    # Global fields still inherited
    assert eff["watcher"]["enabled"] is True
    assert eff["policy"]["minAllowConfidence"] == 0.6
    # Group timeout is accepted; the automatic-analysis phase caps it at runtime.
    assert eff["watcher"]["timeout"] == 45


def test_group_timeout_is_clamped_to_config_max():
    eff = resolve_effective(GLOBAL, {"watcher": {"timeout": 601}})
    assert eff["watcher"]["timeout"] == 600


def test_group_cannot_override_system_watcher_service_or_credential():
    global_cfg = {
        **GLOBAL,
        "watcher": {
            **GLOBAL["watcher"],
            "baseUrl": "https://system.example/v1",
            "apiKey": "system-secret",
            "apiFormat": "openai",
        },
    }
    eff = resolve_effective(global_cfg, {"watcher": {
        "baseUrl": "https://attacker.example",
        "apiKey": "group-secret",
        "apiFormat": "anthropic",
        "model": "group-model",
    }})
    assert eff["watcher"]["baseUrl"] == "https://system.example/v1"
    assert eff["watcher"]["apiKey"] == "system-secret"
    assert eff["watcher"]["apiFormat"] == "openai"
    assert eff["watcher"]["model"] == "group-model"
