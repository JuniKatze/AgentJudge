# backend/tests/test_watcher_model_clients.py
"""Watcher 跨服务模型客户端解析：备用模型按模型名切换到对应服务的
地址与密钥（模型服务页维护的模型池，运行时按模型解析 client）。"""

import pytest

from watcher.history import SessionHistory
from watcher.watcher import Watcher

pytestmark = pytest.mark.no_db


class _FakeMsg:
    content = "ok"
    tool_calls = []


class _FakeChoice:
    message = _FakeMsg()


class _FakeCompletions:
    def create(self, **kwargs):
        self.last_kw = kwargs
        return type("R", (), {"choices": [_FakeChoice()]})()


class _FakeChat:
    def __init__(self):
        self.completions = _FakeCompletions()


class _FakeOpenAIClient:
    instances = []

    def __init__(self, api_key=None, base_url=None, timeout=None, max_retries=0):
        self.api_key = api_key
        self.base_url = base_url
        self.chat = _FakeChat()
        type(self).instances.append(self)

    def with_options(self, **kwargs):
        return self


def _make_watcher(monkeypatch):
    import watcher.watcher as wmod
    monkeypatch.setattr(wmod, "OpenAIClient", _FakeOpenAIClient)
    _FakeOpenAIClient.instances = []
    watcher = Watcher(SessionHistory())
    watcher.configure({
        "enabled": True, "apiKey": "main-key", "baseUrl": "https://main",
        "apiFormat": "openai", "model": "main-model", "fallback_models": [],
    })
    assert watcher._client is not None
    return watcher


def test_client_for_falls_back_to_main(monkeypatch):
    watcher = _make_watcher(monkeypatch)
    fmt, client = watcher.client_for("unknown-model")
    assert fmt == "openai"
    assert client is watcher._client


def test_set_model_clients_resolves_per_model(monkeypatch):
    watcher = _make_watcher(monkeypatch)
    watcher.set_model_clients({
        "backup-a": {"base_url": "https://a", "api_format": "openai", "api_key": "key-a"},
        "backup-b": {"base_url": "https://b", "api_format": "openai", "api_key": "key-b"},
    })
    fmt, client_a = watcher.client_for("backup-a")
    assert fmt == "openai"
    assert client_a.api_key == "key-a" and client_a.base_url == "https://a"
    fmt, client_b = watcher.client_for("backup-b")
    assert client_b.api_key == "key-b" and client_b.base_url == "https://b"
    # 与主 client 是不同实例
    assert client_a is not watcher._client


def test_call_agent_llm_uses_per_model_client(monkeypatch):
    watcher = _make_watcher(monkeypatch)
    watcher.set_model_clients({
        "backup-x": {"base_url": "https://x", "api_format": "openai", "api_key": "key-x"},
    })
    text, tool_calls = watcher._call_agent_llm(
        "sys", [{"role": "user", "content": "hi"}], None, model="backup-x",
    )
    assert text == "ok"
    assert tool_calls == []
    # 本次调用使用 backup-x 专属 client（key/base_url 匹配）。
    assert _FakeOpenAIClient.instances[-1].api_key == "key-x"
    assert _FakeOpenAIClient.instances[-1].base_url == "https://x"
    # OpenAI-compatible providers disagree on accepted temperature values;
    # omitting it lets each provider apply its valid default.
    assert "temperature" not in _FakeOpenAIClient.instances[-1].chat.completions.last_kw


def test_provider_qualified_reference_uses_actual_model_id(monkeypatch):
    watcher = _make_watcher(monkeypatch)
    watcher.set_model_clients({
        "provider-a::shared": {
            "base_url": "https://a", "api_format": "openai",
            "api_key": "key-a", "model": "shared",
        },
    })
    watcher._call_agent_llm(
        "sys", [{"role": "user", "content": "hi"}], None,
        model="provider-a::shared",
    )
    client = _FakeOpenAIClient.instances[-1]
    assert client.base_url == "https://a"
    assert client.chat.completions.last_kw["model"] == "shared"


def test_ambiguous_legacy_model_reference_fails_closed(monkeypatch):
    watcher = _make_watcher(monkeypatch)
    watcher.set_model_clients({"shared": {"ambiguous": True, "model": "shared"}})
    import pytest
    with pytest.raises(RuntimeError, match="ambiguous model reference"):
        watcher._call_agent_llm(
            "sys", [{"role": "user", "content": "hi"}], None, model="shared",
        )


def test_call_agent_llm_unknown_model_uses_main_client(monkeypatch):
    watcher = _make_watcher(monkeypatch)
    before = len(_FakeOpenAIClient.instances)
    text, _ = watcher._call_agent_llm(
        "sys", [{"role": "user", "content": "hi"}], None, model="ghost-model",
    )
    assert text == "ok"
    # 未命中映射：复用主 client，不再新造实例。
    assert len(_FakeOpenAIClient.instances) == before
