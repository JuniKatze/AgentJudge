"""规则模式解释纯函数测试。"""

from engine.explain import explain_pattern


def _rule(**kw) -> dict:
    base = {
        "pattern": r"cat\s+/etc/shadow",
        "source_tool": "bash",
        "action": "deny",
        "severity": "high",
        "reason": "读取系统口令哈希",
        "confidence": 0.95,
        "status": "candidate",
        "evidence": [],
        "shadow_hits": 0,
        "false_positives": 0,
        "support_count": 1,
    }
    base.update(kw)
    return base


def test_summary_and_targets():
    explanation = explain_pattern(_rule())
    assert "口令哈希" in explanation["summary"]
    assert any("口令" in target or "/etc/shadow" in target for target in explanation["targets"])
    assert explanation["matched_shape"]
    assert explanation["advice"]["recommendation"] in ("promote", "observe", "reject")
    assert "治理建议" in explanation["plain"]


def test_invalid_pattern_is_explained_as_invalid():
    explanation = explain_pattern(_rule(pattern="([", reason="broken"))
    assert "不合法" in explanation["summary"]
    assert explanation["warnings"]
    assert not explanation["targets"]
    assert explanation["matched_shape"] == ""


def test_overbroad_pattern_warns_about_benign_corpus():
    explanation = explain_pattern(_rule(pattern=r"rm\s+-rf"))
    assert any("过宽" in warning or "良性" in warning for warning in explanation["warnings"])
    assert any("过宽" in risk for risk in explanation["risk_factors"])


def test_unknown_target_is_flagged_for_human_review():
    explanation = explain_pattern(_rule(pattern=r"foo[0-9]{2}bar"))
    assert not explanation["targets"]
    assert "未识别出特定敏感目标" in explanation["summary"]


def test_conflict_and_feedback_evidence_are_reflected():
    evidence = [
        {"type": "conflict_warning", "warnings": ["与规则 #3 的 pattern 互相包含，命中范围重叠"]},
        {"type": "false_positive_feedback", "note": "误杀正常构建", "toolCallId": "call_1"},
        {"toolCallId": "call_abc123def456", "reason": "watcher 研判"},
        {"type": "support", "groupId": "production"},
    ]
    explanation = explain_pattern(_rule(evidence=evidence, false_positives=1))
    assert any("互相包含" in warning for warning in explanation["warnings"])
    assert any("误报" in risk for risk in explanation["risk_factors"])
    assert any("call_abc123" in note for note in explanation["evidence_notes"])
    assert any("同类观测支持" in note for note in explanation["evidence_notes"])


def test_inspect_action_and_tool_scope_show_up():
    explanation = explain_pattern(_rule(source_tool="exec", action="inspect"))
    assert "exec" in explanation["summary"]
    assert "Watcher 深度检查" in explanation["summary"]
