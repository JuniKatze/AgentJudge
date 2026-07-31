"""一次性签名审批令牌（DESIGN §15 第 8 项）测试。"""

from setting.sign import sign_decision, verify_decision

SECRET = b"0123456789abcdef" * 2


def test_sign_verify_roundtrip():
    token = sign_decision(SECRET, "host-a", "call-1", "allow", ttl_seconds=3600)
    ok, reason = verify_decision(SECRET, token, "host-a", "call-1", "allow")
    assert ok is True
    assert reason == "ok"


def test_verify_rejects_wrong_host_and_action():
    token = sign_decision(SECRET, "host-a", "call-1", "allow", ttl_seconds=3600)
    assert verify_decision(SECRET, token, "host-b", "call-1", "allow")[0] is False
    assert verify_decision(SECRET, token, "host-a", "call-1", "deny")[0] is False


def test_verify_rejects_tampered_token():
    token = sign_decision(SECRET, "host-a", "call-1", "allow", ttl_seconds=3600)
    tampered = token[:-1] + ("0" if token[-1] != "0" else "1")
    assert verify_decision(SECRET, tampered, "host-a", "call-1", "allow")[0] is False


def test_verify_rejects_expired_token():
    import time
    token = sign_decision(SECRET, "host-a", "call-1", "allow", ttl_seconds=60)
    ok, reason = verify_decision(
        SECRET, token, "host-a", "call-1", "allow",
        now=time.time() + 3600,
    )
    assert ok is False
    assert "过期" in reason


def test_sign_requires_secret():
    try:
        sign_decision(b"", "host-a", "call-1", "allow")
    except RuntimeError:
        pass
    else:
        raise AssertionError("expected RuntimeError for empty secret")
