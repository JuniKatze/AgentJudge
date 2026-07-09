import json
from agentjudge.engine.rules import RulesEngine

def _engine(tmp_path):
    b = tmp_path / "builtin.json"
    b.write_text(json.dumps([
        {"id": "etc-shadow", "pattern": "/etc/shadow", "reason": "read shadow"},
    ]), encoding="utf-8")
    return RulesEngine(b, tmp_path / "active.json")

def test_disabled_id_is_skipped(tmp_path):
    e = _engine(tmp_path)
    assert e.check("bash", {"command": "cat /etc/shadow"}).rule_id == "etc-shadow"
    assert e.check("bash", {"command": "cat /etc/shadow"}, disabled_ids={"etc-shadow"}) is None

def test_extra_host_rule_matches(tmp_path):
    e = _engine(tmp_path)
    extra = [{"id": "h-mkfs", "pattern": r"mkfs\.", "reason": "format disk"}]
    hit = e.check("bash", {"command": "mkfs.ext4 /dev/sda"}, extra_rules=extra)
    assert hit.rule_id == "h-mkfs" and hit.source == "host"

def test_invalid_extra_regex_is_skipped(tmp_path):
    e = _engine(tmp_path)
    assert e.check("bash", {"command": "x"}, extra_rules=[{"id": "bad", "pattern": "("}]) is None
