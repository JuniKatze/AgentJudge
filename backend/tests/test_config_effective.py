# dashboard/tests/test_config_effective.py
import pytest
from agentjudge.store.store_pg import ConfigStore


@pytest.fixture
async def config():
    cs = ConfigStore()
    await cs.init()
    return cs


async def test_effective_for_overlays_override(config):
    eff = config.effective_for({"policy": {"maxAutoAllowSeverity": "critical"}})
    assert eff["policy"]["maxAutoAllowSeverity"] == "critical"
    assert eff["dlp"]["enabled"] is True              # inherited default
    base = config.effective_for({})
    assert base["policy"]["maxAutoAllowSeverity"] == config.policy()["maxAutoAllowSeverity"]
