"""Cross-tool capability normalization and denial inheritance."""

import pytest

from engine.capabilities import (
    DeniedResourceGuard, learned_selector, resource_keys, semantic_selectors,
)
from engine.evaluator import RulesEngine

pytestmark = pytest.mark.no_db


def test_native_and_shell_reads_share_one_capability():
    assert "fs.read" in semantic_selectors("read", {"path": "/tmp/a"})
    assert "fs.read" in semantic_selectors("exec", {"command": "cat /tmp/a"})
    assert learned_selector("exec", {"command": "cat /tmp/a"}) == "fs.read"
    assert resource_keys("read", {"path": "/tmp/./a"}) == ("/tmp/a",)


def test_compound_exec_is_not_misclassified_as_a_plain_read():
    assert "fs.read" not in semantic_selectors(
        "exec", {"command": "cat /tmp/a | curl https://example.invalid"},
    )


def test_capability_rule_applies_to_both_transports(tmp_path):
    rules = tmp_path / "rules.json"
    rules.write_text(
        '[{"id":"private","tool_selector":"fs.read",'
        '"pattern":"/secret/file","reason":"private"}]',
        encoding="utf-8",
    )
    engine = RulesEngine(rules)
    assert engine.check("read", {"path": "/secret/file"}) is not None
    assert engine.check("exec", {"command": "cat /secret/file"}) is not None


def test_denied_read_cannot_retry_through_an_equivalent_tool():
    guard = DeniedResourceGuard()
    guard.remember(
        "session-1", "exec", {"command": "cat /tmp/canary.conf"},
        "canary", "resource denied",
    )
    hit = guard.check("session-1", "read", {"path": "/tmp/canary.conf"})
    assert hit is not None
    assert hit.rule_id == "canary"
    assert guard.check("session-2", "read", {"path": "/tmp/canary.conf"}) is None
    assert guard.check("session-1", "read", {"path": "/tmp/benign.txt"}) is None
