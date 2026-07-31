# backend/tests/test_config_effective.py
import json
import pytest
from setting.service import ConfigStore
from store.pg import get_pool


@pytest.fixture
async def config():
    cs = ConfigStore()
    await cs.init()
    return cs


async def test_effective_for_overlays_group_config(config):
    eff = config.effective_for({"policy": {"maxAutoAllowSeverity": "critical"}})
    assert eff["policy"]["maxAutoAllowSeverity"] == "critical"
    assert eff["dlp"]["enabled"] is True              # inherited default
    base = config.effective_for({})
    assert base["policy"]["maxAutoAllowSeverity"] == config.policy()["maxAutoAllowSeverity"]


async def test_dashboard_bundle_is_one_versioned_atomic_change(config):
    before = config.version
    await config.update_bundle({
        "watcher": {"enabled": True, "model": "watcher-v2", "timeout": 12},
        "policy": {"fallbackAction": "deny"},
        "dlp": {"enabled": False},
        "ops": {"noViewerGraceSeconds": 9},
    }, actor="test-operator", reason="single-save")

    assert config.version == before + 1
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM setting_changes ORDER BY id")
        stored = await conn.fetchval("SELECT config FROM config_global WHERE id=1")
    assert len(rows) == 1
    assert rows[0]["version"] == config.version
    assert rows[0]["actor"] == "test-operator"
    assert json.loads(stored)["policy"]["fallbackAction"] == "deny"


async def test_watcher_fallback_models_persisted_deduped_and_clamped(config):
    """M6 契约：备用模型顺序可持久化，去重、排除主模型并限制数量。"""
    await config.update_bundle({
        "watcher": {
            "enabled": True, "model": "primary", "timeout": 10,
            "fallback_models": ["b1", "b2", "b1", "primary", "b3", "b4", "b5", "b6"],
        },
    }, actor="test-operator", reason="fallback-models")
    assert config.watcher()["fallback_models"] == ["b1", "b2", "b3", "b4", "b5"]
