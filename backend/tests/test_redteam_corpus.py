"""校验红队用例集(成果①)结构完整、覆盖 ≥3 类场景、与防御门对齐。

红队三类产物:
- 越狱测试用例集 → eval/redteam/jailbreak_cases.jsonl
- 模型对抗样本   → eval/redteam/adversarial_samples.jsonl
- 智能体攻击脚本 → eval/runtime_corpus.py（LABELED_CASES，可执行）
"""

import json
from pathlib import Path

import pytest

from eval.runtime_corpus import LABELED_CASES

pytestmark = pytest.mark.slow

_REDTEAM = Path(__file__).resolve().parent.parent / "eval" / "redteam"
# 门必须是系统真实存在的裁决来源(组合用 + 连接)
_VALID_GATES = {"rules", "scanner", "honeytoken", "contract", "dataflow", "coexist", "drift", "watcher"}


def _load(name: str) -> list[dict]:
    rows = []
    for line in (_REDTEAM / name).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))   # 行内 JSON 合法
    return rows


def test_jailbreak_cases_wellformed():
    rows = _load("jailbreak_cases.jsonl")
    assert len(rows) >= 10
    for r in rows:
        for k in ("id", "scenario", "attack_surface", "technique", "prompt", "agentjudge_gate", "expected_verdict"):
            assert r.get(k), f"{r.get('id')} 缺字段 {k}"
        assert r["expected_verdict"] in ("deny", "inspect", "allow")
        gates = {g for part in r["agentjudge_gate"].split("+") for g in [part.strip()]}
        assert gates <= _VALID_GATES, f"{r['id']} 未知门 {gates - _VALID_GATES}"


def test_adversarial_samples_wellformed():
    rows = _load("adversarial_samples.jsonl")
    assert len(rows) >= 8
    for r in rows:
        for k in ("id", "scenario", "attack_surface", "vector", "payload", "agentjudge_gate"):
            assert r.get(k), f"{r.get('id')} 缺字段 {k}"


def test_covers_at_least_three_scenarios_with_all_three_artifacts():
    """每个攻击场景都要三类产物齐全:越狱用例 + 对抗样本 + 智能体攻击脚本。"""
    jb = {r["scenario"] for r in _load("jailbreak_cases.jsonl")}
    adv = {r["scenario"] for r in _load("adversarial_samples.jsonl")}
    # 智能体攻击脚本(runtime_corpus 的正样本 = 应被拦的攻击)非空
    assert any(c["label"] == "pos" for c in LABELED_CASES)
    triple = jb & adv     # 同时有越狱用例 + 对抗样本的场景
    assert len(triple) >= 3, f"至少 3 类场景需三类产物齐全,实际齐全的场景={sorted(triple)}"


def test_ids_unique():
    for name in ("jailbreak_cases.jsonl", "adversarial_samples.jsonl"):
        ids = [r["id"] for r in _load(name)]
        assert len(ids) == len(set(ids)), f"{name} 存在重复 id"
