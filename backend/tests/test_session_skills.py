"""Tests for dashboard/app/store/session_skills.py — 会话技能解析（TDD，Part 1）。"""

from agentjudge.store.session_skills import active_skills


# ── 测试 1：known 列表过滤，返回出现在 prompt 中的子集（已排序）────────────────

def test_known_list_filters_to_mentioned_skills() -> None:
    """known 提供时，返回 prompt 中以完整词出现的 skill 子集，结果已排序。"""
    known = ["note-organizer", "gist-publisher", "weather"]
    prompt = "You have note-organizer and gist-publisher available."
    result = active_skills(prompt, known=known)
    assert result == ["gist-publisher", "note-organizer"]


# ── 测试 2：无 known，从 XML 风格标签中提取 skill 名────────────────────────────

def test_no_known_extracts_xml_skill_tag() -> None:
    """known=None 时，从 <skill name="..."> 标签中提取 skill 名。"""
    prompt = 'Loaded: <skill type="guard" name="safety-executor"> active.'
    result = active_skills(prompt)
    assert result == ["safety-executor"]


# ── 测试 3：无 known，从路径引用 skills/.../SKILL.md 中提取──────────────────────

def test_no_known_extracts_path_reference() -> None:
    """known=None 时，从 skills/<name>/SKILL.md 路径引用中提取 skill 名。"""
    prompt = "Skill loaded from /skills/web-tools-guide/SKILL.md at startup."
    result = active_skills(prompt)
    assert result == ["web-tools-guide"]


# ── 测试 4：空 prompt 返回空列表──────────────────────────────────────────────────

def test_empty_prompt_returns_empty() -> None:
    """空 prompt → 返回 []。"""
    assert active_skills("") == []
    assert active_skills("", known=["note-organizer"]) == []
