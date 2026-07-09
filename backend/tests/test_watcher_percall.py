import asyncio
from agentjudge.engine.history import SessionHistory
from agentjudge.engine.watcher import Watcher


def test_disabled_per_host_falls_back_without_llm():
    w = Watcher(SessionHistory())
    called = {"n": 0}
    w._call_llm = lambda *a, **k: called.__setitem__("n", called["n"] + 1) or "{}"
    out = asyncio.run(w.evaluate("s", "bash", {"command": "ls"}, None, enabled=False))
    assert out["decision"] == "ask" and "watcher_disabled" in out["signals"]
    assert called["n"] == 0                          # never hit the LLM


def test_model_override_passed_to_call():
    w = Watcher(SessionHistory())
    seen = {}
    w._client = object(); w._format = "openai"; w._model = "deepseek-chat"
    def fake(system, user, model=None):
        seen["model"] = model
        return '{"reasoning":"x","decision":"allow","reason":"ok","severity":"low","confidence":0.9,"signals":[],"suggested_pattern":null,"suggested_rule_type":null}'
    w._call_llm = fake
    asyncio.run(w.evaluate("s", "bash", {"command": "ls"}, None, model="deepseek-reasoner"))
    assert seen["model"] == "deepseek-reasoner"
