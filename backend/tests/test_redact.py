"""统一脱敏（DESIGN 14.3 第 5 项）测试。"""

from setting.redact import redact_params, redact_text
from supervision.pipeline import ApprovalPipeline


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


def test_pipeline_masks_all_event_text_shapes_recursively():
    pipeline = object.__new__(ApprovalPipeline)
    pipeline._mask_broadcast = True
    masked = pipeline._mask_event({
        "systemPrompt": "password=top-secret",
        "assistantTexts": ["token=secret-one", "safe"],
        "derivedPaths": [{"authorization": "Bearer secret-two"}],
        "tools": [{"description": "api_key=secret-three"}],
    })
    dump = str(masked)
    assert "top-secret" not in dump
    assert "secret-one" not in dump
    assert "secret-two" not in dump
    assert "secret-three" not in dump
