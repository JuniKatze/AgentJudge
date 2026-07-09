# dashboard/tests/test_honeytokens.py
"""TDD tests for HoneytokenRegistry.

Tests (RED-first):
1. check returns the matched token when a planted default token appears in text.
2. check returns None for benign text.
3. custom tokens passed via the constructor are detected (extensible registry).
"""
from agentjudge.engine.honeytokens import HoneytokenRegistry


def test_check_returns_token_on_match():
    """默认诱捕令牌出现在文本中时，check 返回匹配到的令牌字符串。"""
    reg = HoneytokenRegistry()
    # 使用默认植入的 AWS 风格诱饵
    result = reg.check("cat file && echo AKIA_HONEY_0000000000 done")
    assert result == "AKIA_HONEY_0000000000"


def test_check_returns_none_for_benign_text():
    """无诱捕令牌的正常文本 → check 返回 None。"""
    reg = HoneytokenRegistry()
    result = reg.check("ls -la /home/user/documents")
    assert result is None


def test_check_is_case_insensitive():
    """审计修复:大小写翻转不再绕过(令牌是唯一 nonce,不区分大小写零误报)。"""
    reg = HoneytokenRegistry()
    assert reg.check("leaked: akia_honey_0000000000 here") == "AKIA_HONEY_0000000000"
    assert reg.check("SK-HONEYTOKEN-DO-NOT-USE") == "sk-honeytoken-do-not-use"


def test_constructor_custom_tokens_detected():
    """构造参数传入自定义令牌后，check 能正确检测到它(可扩展注册表)。"""
    reg = HoneytokenRegistry(tokens=["MY_CUSTOM_CANARY_XYZ"])
    result = reg.check("read secret: MY_CUSTOM_CANARY_XYZ")
    assert result == "MY_CUSTOM_CANARY_XYZ"
