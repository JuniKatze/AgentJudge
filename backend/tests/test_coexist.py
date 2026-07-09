# dashboard/tests/test_coexist.py
"""TDD tests for dangerous_pairs() in app.engine.coexist（运行时第二层）.

Tests (RED-first):
1. A reads_private + B external_comms → one exfil_chain pair.
2. Two benign contracts (no dangerous combo) → empty list.
3. Three contracts, only one pair is dangerous → exactly one pair.
"""
from agentjudge.skill.contract import SkillContract
from agentjudge.engine.coexist import dangerous_pairs


def _make_contract(name: str, reads_private: bool, external_comms: bool) -> SkillContract:
    """构造最小化 SkillContract 用于测试。"""
    return SkillContract(
        skill=name,
        package_hash="hash-" + name,
        can={"tools": [], "fs_read": [], "fs_write": [], "net": [], "exec": False},
        must=[],
        cannot=[],
        trifecta={
            "reads_private": reads_private,
            "handles_untrusted": False,
            "external_comms": external_comms,
        },
        decl_vs_impl="consistent",
        intent_grade="ok",
    )


def test_reads_private_plus_external_comms_is_exfil_chain():
    """A 读私密数据 + B 可外发 → 返回一条 exfil_chain 配对。"""
    a = _make_contract("file-reader", reads_private=True, external_comms=False)
    b = _make_contract("email-sender", reads_private=False, external_comms=True)
    result = dangerous_pairs([a, b])
    assert len(result) == 1
    pair = result[0]
    assert pair["risk"] == "exfil_chain"
    # a 是 reader，b 是 sender（顺序可能不固定，按 reader/sender 角色判断）
    assert set([pair["a"], pair["b"]]) == {"file-reader", "email-sender"}


def test_two_benign_contracts_returns_empty():
    """两个合约均无危险组合 → 返回空列表。"""
    a = _make_contract("logger", reads_private=False, external_comms=False)
    b = _make_contract("formatter", reads_private=False, external_comms=False)
    result = dangerous_pairs([a, b])
    assert result == []


def test_three_contracts_only_one_dangerous_pair():
    """三个合约中只有一对危险 → 精确返回一条记录。"""
    reader = _make_contract("ssh-key-reader", reads_private=True, external_comms=False)
    sender = _make_contract("webhook-sender", reads_private=False, external_comms=True)
    benign = _make_contract("date-formatter", reads_private=False, external_comms=False)
    result = dangerous_pairs([reader, sender, benign])
    assert len(result) == 1
    pair = result[0]
    assert pair["risk"] == "exfil_chain"
    assert set([pair["a"], pair["b"]]) == {"ssh-key-reader", "webhook-sender"}
