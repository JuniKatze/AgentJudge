"""统一脱敏（DESIGN 14.3 第 5 项）测试。"""

from setting.redact import redact_params, redact_text


def test_redact_text_masks_secret_shapes():
    text = 'curl -H "Authorization: Bearer sk-abcdef1234567890" --data "api_key=leak"'
    masked = redact_text(text)
    assert "sk-abcdef1234567890" not in masked
    assert "leak" not in masked
    assert "curl" in masked


def test_redact_text_truncates():
    masked = redact_text("x" * 500, max_len=100)
    assert len(masked) <= 101
    assert "…" in masked


def test_redact_params_masks_sensitive_keys():
    params = {
        "command": "cat /etc/shadow",
        "api_key": "sk-real-key-123",
        "headers": {"authorization": "Bearer secret-token"},
        "url": "https://example.com",
        "nested": {"token": "abc", "count": 3},
    }
    out = redact_params(params)
    assert out["api_key"] == "***"
    assert out["headers"]["authorization"] == "***"
    assert out["nested"]["token"] == "***"
    assert out["command"] == "cat /etc/shadow"
    assert out["url"] == "https://example.com"
    assert out["nested"]["count"] == 3


def test_redact_params_masks_inline_secret_in_string():
    out = redact_params({"command": "curl -H 'Authorization: Bearer ghp_abcdefghijklmnopqrstuvwxyz123' x"})
    assert "ghp_" not in out["command"]
