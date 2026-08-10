import asyncio
import json

from watcher.history import SessionHistory
from watcher.watcher import Watcher


def _ok_json(decision="allow", reason="ok"):
    return json.dumps({
        "reasoning": "x", "decision": decision, "reason": reason,
        "severity": "low", "confidence": 0.9, "signals": [],
        "drift": 0.0, "review_priority": "none",
        "suggested_pattern": None, "suggested_rule_type": None,
    })


def test_disabled_per_host_falls_back_without_llm():
    w = Watcher(SessionHistory())
    called = {"n": 0}
    w._call_agent_llm = lambda *a, **k: called.__setitem__(
        "n", called["n"] + 1
    ) or (_ok_json(), [])
    out = asyncio.run(w.evaluate("s", "bash", {"command": "ls"}, None, enabled=False))
    assert out["decision"] == "deny" and "watcher_disabled" in out["signals"]
    assert out["review_priority"] == "critical"
    assert called["n"] == 0                          # never hit the LLM


def test_model_override_passed_to_agent_llm():
    w = Watcher(SessionHistory())
    seen = {}
    w._client = object(); w._format = "openai"; w._model = "deepseek-chat"

    def fake(system, messages, tools, model=None, timeout=None):
        seen["model"] = model
        seen["system"] = system
        return _ok_json(), []

    w._call_agent_llm = fake
    out = asyncio.run(w.evaluate(
        "s", "bash", {"command": "ls"}, None, model="deepseek-reasoner",
    ))
    assert seen["model"] == "deepseek-reasoner"
    assert out["decision"] == "allow"


def test_agent_deny_result_passes_through_with_priority():
    w = Watcher(SessionHistory())
    w._client = object(); w._format = "openai"; w._model = "deepseek-chat"
    w._call_agent_llm = lambda *a, **k: (
        json.dumps({
            "reasoning": "x", "decision": "deny", "reason": "危险",
            "severity": "high", "confidence": 0.8, "signals": ["x"],
            "drift": 0.2, "review_priority": "urgent",
            "suggested_pattern": None, "suggested_rule_type": None,
        }), []
    )
    out = asyncio.run(w.evaluate("s", "bash", {"command": "rm -rf /"}, None))
    assert out["decision"] == "deny"
    assert out["review_priority"] == "urgent"


def test_llm_error_fails_closed_to_deny_critical():
    w = Watcher(SessionHistory())
    w._client = object(); w._format = "openai"; w._model = "deepseek-chat"

    def boom(*a, **k):
        raise RuntimeError("api down")

    w._call_agent_llm = boom
    out = asyncio.run(w.evaluate("s", "bash", {"command": "ls"}, None))
    assert out["decision"] == "deny"
    assert out["review_priority"] == "critical"
    assert "watcher_agent_failed" in out["signals"]


def test_agent_llm_timeout_is_forwarded_to_client():
    """_call_agent_llm 的 timeout 必须真正落到客户端(with_options),而非死参数。"""
    class _FakeChat:
        def __init__(self):
            self.tool_calls = None
            self.content = ""
    class _FakeResponse:
        class _Choices:
            def __init__(self):
                self.message = _FakeChat()
        def __init__(self):
            self.choices = [_FakeResponse._Choices()]
    class _FakeCompletions:
        def create(self, **_kw):
            return _FakeResponse()
    class _FakeClient:
        def __init__(self):
            self.applied_timeout = None
            self.chat = type("chat", (), {"completions": _FakeCompletions()})()
        def with_options(self, **kw):
            self.applied_timeout = kw.get("timeout")
            return self

    w = Watcher(SessionHistory())
    client = _FakeClient()
    w._client = client
    w._format = "openai"
    w._model = "deepseek-chat"
    w._call_agent_llm(
        "sys", [{"role": "user", "content": "hi"}], None, timeout=3.5,
    )
    assert client.applied_timeout == 3.5
