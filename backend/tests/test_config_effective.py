# dashboard/tests/test_config_effective.py
from agentjudge.store.config import ConfigStore

def test_effective_for_overlays_override(tmp_path):
    cs = ConfigStore(tmp_path / "config.json"); cs.load()
    eff = cs.effective_for({"policy": {"maxAutoAllowSeverity": "critical"}})
    assert eff["policy"]["maxAutoAllowSeverity"] == "critical"
    assert eff["dlp"]["enabled"] is True              # inherited default
    base = cs.effective_for({})
    assert base["policy"]["maxAutoAllowSeverity"] == cs.policy()["maxAutoAllowSeverity"]
