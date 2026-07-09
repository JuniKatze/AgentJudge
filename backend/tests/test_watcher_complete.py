"""Watcher.complete / is_configured — 静态体检层「言」LLM 精修的适配器。

complete() 把 watcher 已配的 DeepSeek 客户端封成 `llm(prompt)->str|None`,供
`extract_contract(..., llm=watcher.complete)` 复用。核心保证:未配置或调用失败 →
返回 None(声明抽取据此回退正则地板),绝不抛错。
"""

from agentjudge.engine.history import SessionHistory
from agentjudge.engine.watcher import Watcher


def _watcher() -> Watcher:
    return Watcher(SessionHistory())


def test_unconfigured_is_not_configured_and_complete_returns_none():
    w = _watcher()  # 未 configure → 无客户端
    assert w.is_configured is False
    assert w.complete("任意 prompt") is None


def test_configured_complete_returns_text(monkeypatch):
    w = _watcher()
    w._client = object()          # 模拟"已配置"
    w._format = "openai"
    w._model = "deepseek-chat"
    monkeypatch.setattr(w, "_call_llm", lambda sys, usr, model=None: "hello-from-llm")
    assert w.is_configured is True
    assert w.complete("prompt") == "hello-from-llm"


def test_complete_swallows_client_error_returns_none(monkeypatch):
    w = _watcher()
    w._client = object()
    w._format = "openai"

    def _boom(*_a, **_k):
        raise RuntimeError("api down")

    monkeypatch.setattr(w, "_call_llm", _boom)
    # 抛错被吞掉 → None(体检不因 LLM 抖动失败)
    assert w.complete("prompt") is None
