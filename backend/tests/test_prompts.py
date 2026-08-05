"""prompts 工具函数测试(v2)。"""

import json

from watcher.prompts import extract_first_json


def test_extract_first_json_direct():
    assert extract_first_json('{"decision":"allow"}')["decision"] == "allow"


def test_extract_first_json_fenced():
    text = '```json\n{"decision":"deny"}\n```'
    assert extract_first_json(text)["decision"] == "deny"


def test_extract_first_json_nested_without_fence():
    """正则兜底改扫描器后,任意深度嵌套都能提取。"""
    payload = {
        "decision": "allow",
        "signals": [{"name": "x", "detail": {"level": 1}}],
        "nested": {"a": {"b": {"c": [1, 2, 3]}}},
    }
    text = f"推理过程……\n{json.dumps(payload, ensure_ascii=False)}\n推理结束"
    out = extract_first_json(text)
    assert out is not None
    assert out["decision"] == "allow"
    assert out["signals"][0]["detail"]["level"] == 1
    assert out["nested"]["a"]["b"]["c"] == [1, 2, 3]


def test_extract_first_json_invalid_returns_none():
    assert extract_first_json("完全没有 JSON") is None
    assert extract_first_json('{"a": }') is None
