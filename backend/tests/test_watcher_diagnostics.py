"""Watcher 可诊断性与备用模型降级测试。"""

import json

import pytest
import server
from watcher.diagnostics import WatcherDiagnostics, mask_secrets
from watcher.history import SessionHistory
from watcher.prompts import FAIL_SAFE_DECISION
from watcher.watcher import Watcher

pytestmark = pytest.mark.no_db


# ── 脱敏 ──

def test_mask_secrets_hides_credential_shapes():
    text = 'curl -H "Authorization: Bearer sk-abcdef1234567890" https://x --data "api_key=topsecret"'
    masked = mask_secrets(text, 200)
    assert "sk-abcdef1234567890" not in masked
    assert "topsecret" not in masked
    assert "***" in masked
    assert "curl" in masked


def test_mask_secrets_truncates_long_text():
    masked = mask_secrets("x" * 1000, max_len=100)
    assert len(masked) == 101  # 100 + 省略号
    assert masked.endswith("…")


def test_diagnostics_ring_buffer_is_bounded_and_newest_first():
    diag = WatcherDiagnostics(limit=10)
    for i in range(15):
        diag.record({"id": str(i)})
    entries = diag.recent(20)
    assert [entry["id"] for entry in entries] == [str(i) for i in range(14, 4, -1)]
    assert len(entries) == 10


# ── 备用模型降级 ──

class _FlakyWatcher(Watcher):
    def __init__(self, plan: dict):
        super().__init__(SessionHistory())
        self._plan = plan
        self._client = object()   # 假装已配置
        self._format = "openai"

    def _call_agent_llm(self, system_prompt, messages, tools,
                        model=None, timeout=None):
        behavior = self._plan.get(model or self._model)
        if behavior is None:
            raise RuntimeError(f"unknown model {model}")
        exc, text = behavior
        if exc:
            raise exc
        return text, []


def _ok_json(decision="allow", reason="ok"):
    return json.dumps({
        "decision": decision, "reason": reason, "severity": "low",
        "confidence": 0.9, "signals": [], "drift": 0.0,
        "review_priority": "none",
        "suggested_pattern": None, "suggested_rule_type": None,
    })


async def test_fallback_model_used_on_explicit_sdk_timeout():
    watcher = _FlakyWatcher({
        "model-a": (TimeoutError("slow"), ""),
        "model-b": (None, _ok_json()),
    })
    watcher._model = "model-a"
    watcher._fallback_models = ["model-b"]

    result = await watcher.evaluate("s1", "bash", {"command": "ls"}, None)
    assert result["decision"] == "allow"
    assert result["watcher_model"] == "model-b"
    assert result["watcher_attempts"] == [
        {"model": "model-a", "status": "timeout"},
        {"model": "model-b", "status": "ok"},
    ]
    entry = watcher.diagnostics.recent(1)[0]
    assert entry["outcome"] == "fallback_ok"
    assert entry["degradation"] == "fallback_used"
    assert entry["model"] == "model-b"
    assert entry["attempts"][0]["cause"] == "provider_timeout"
    assert entry["attempts"][0]["llm_call_count"] == 1
    assert entry["attempts"][1]["status"] == "ok"
    assert entry["diagnosis"]["category"] == "fallback_recovered"
    assert entry["queue_ms"] >= 0
    assert entry["sent"]["args"]


async def test_fallback_model_used_on_parse_failure():
    watcher = _FlakyWatcher({
        "model-a": (None, "this is not json"),
        "model-b": (None, _ok_json("deny", "危险")),
    })
    watcher._model = "model-a"
    watcher._fallback_models = ["model-b"]

    result = await watcher.evaluate("s1", "bash", {"command": "cat /etc/shadow"}, None)
    assert result["decision"] == "deny"
    assert result["watcher_model"] == "model-b"
    assert result["watcher_attempts"][0]["status"] == "parse_failure"
    assert result["watcher_attempts"][1]["status"] == "ok"


async def test_all_models_fail_returns_fail_safe_and_records_error():
    watcher = _FlakyWatcher({
        "model-a": (TimeoutError("slow"), ""),
        "model-b": (RuntimeError("boom"), ""),
    })
    watcher._model = "model-a"
    watcher._fallback_models = ["model-b"]

    result = await watcher.evaluate("s1", "bash", {"command": "ls"}, None)
    assert result["decision"] == FAIL_SAFE_DECISION
    entry = watcher.diagnostics.recent(1)[0]
    assert entry["outcome"] in ("timeout", "llm_error")
    assert entry["degradation"] in ("timeout", "llm_error")
    assert entry["attempted_models"] == ["model-a", "model-b"]
    assert entry["error"]


async def test_disabled_watcher_records_diagnostics():
    watcher = Watcher(SessionHistory())
    result = await watcher.evaluate("s1", "bash", {"command": "ls"}, None, enabled=False)
    assert result["decision"] == FAIL_SAFE_DECISION
    entry = watcher.diagnostics.recent(1)[0]
    assert entry["outcome"] == "disabled"
    assert entry["degradation"] == "disabled"
    assert entry["reason"]


# ── 端点 ──

async def test_diagnostics_endpoint_returns_recent_entries():
    watcher = Watcher(SessionHistory())
    await watcher.evaluate("s1", "bash", {"command": "ls"}, None, enabled=False)
    old = getattr(server._state, "watcher", None)
    server._state.watcher = watcher
    try:
        response = await server.watcher_diagnostics(limit=10)
        payload = response
        assert payload["count"] == 1
        assert payload["entries"][0]["outcome"] == "disabled"
    finally:
        if old is not None:
            server._state.watcher = old
        else:
            delattr(server._state, "watcher")
