"""Tests for SkillStore — Part 1 of Task A4+A5.

使用 tmp_path 隔离每个测试的 sqlite 文件。
"""
import pytest
from pathlib import Path
from datetime import datetime

from agentjudge.skill.contract import SkillContract
from agentjudge.skill.store import SkillStore


# ── 构造测试用 contract ────────────────────────────────────────────────────────

def _make_contract(name: str = "test-skill", pkg_hash: str = "abc123") -> SkillContract:
    return SkillContract(
        skill=name,
        package_hash=pkg_hash,
        can={"tools": ["read"], "fs_read": [], "fs_write": [], "net": [], "exec": False},
        must=[],
        cannot=[],
        trifecta={"reads_private": False, "handles_untrusted": False, "external_comms": False},
        decl_vs_impl="consistent",
        intent_grade="ok",
    )


def _make_findings() -> list[dict]:
    return [
        {
            "rule_id": "PI-001",
            "category": "prompt_injection",
            "severity": "critical",
            "message": "测试发现",
            "evidence": "ignore previous instructions",
            "where": "SKILL.md",
        }
    ]


# ── 测试 1: upsert 后 get 返回完整的 contract + risk + status ─────────────────

def test_upsert_then_get_returns_contract_risk_status(tmp_path):
    store = SkillStore(tmp_path / "skills.db")
    store.init()

    contract = _make_contract("alpha", "hash-aaa")
    findings = _make_findings()

    store.upsert(contract, findings, "high")

    result = store.get("alpha")
    assert result is not None, "get() 应当返回已 upsert 的 skill"

    # contract 应当能够 round-trip
    got_contract = result["contract"]
    assert got_contract["skill"] == "alpha"
    assert got_contract["package_hash"] == "hash-aaa"
    assert got_contract["intent_grade"] == "ok"
    assert got_contract["decl_vs_impl"] == "consistent"
    assert got_contract["trifecta"]["reads_private"] is False

    # findings 应完整保存
    assert len(result["findings"]) == 1
    assert result["findings"][0]["rule_id"] == "PI-001"

    # risk 和 status
    assert result["risk"] == "high"
    assert result["status"] == "active"

    store.close()


# ── 测试 2: 同名再次 upsert 新 hash → get 反映最新 hash ───────────────────────

def test_re_upsert_with_new_hash_updates_get(tmp_path):
    store = SkillStore(tmp_path / "skills.db")
    store.init()

    store.upsert(_make_contract("beta", "hash-v1"), [], "low")
    store.upsert(_make_contract("beta", "hash-v2"), _make_findings(), "critical")

    result = store.get("beta")
    assert result is not None
    # 应反映最新的 hash
    assert result["hash"] == "hash-v2"
    assert result["risk"] == "critical"
    assert result["status"] == "active"
    assert len(result["findings"]) == 1

    store.close()


# ── 测试 3: list() 包含已 upsert 的 skill ─────────────────────────────────────

def test_list_includes_upserted_skill(tmp_path):
    store = SkillStore(tmp_path / "skills.db")
    store.init()

    store.upsert(_make_contract("epsilon", "hash-eps"), [], "low")

    items = store.list()
    assert len(items) >= 1
    names = [item["name"] for item in items]
    assert "epsilon" in names

    # list 只含摘要字段
    item = next(i for i in items if i["name"] == "epsilon")
    assert "risk" in item
    assert "status" in item
    assert "hash" in item

    store.close()


# ── 测试 5: get_by_hash ────────────────────────────────────────────────────────

def test_get_by_hash_returns_correct_skill(tmp_path):
    store = SkillStore(tmp_path / "skills.db")
    store.init()

    store.upsert(_make_contract("zeta", "unique-hash-999"), [], "low")

    result = store.get_by_hash("unique-hash-999")
    assert result is not None
    assert result["contract"]["skill"] == "zeta"

    # 不存在的哈希返回 None
    assert store.get_by_hash("nonexistent") is None

    store.close()


# ── 测试 6: 不存在的 skill 返回 None ──────────────────────────────────────────

def test_get_nonexistent_returns_none(tmp_path):
    store = SkillStore(tmp_path / "skills.db")
    store.init()
    assert store.get("no-such-skill") is None
    store.close()
