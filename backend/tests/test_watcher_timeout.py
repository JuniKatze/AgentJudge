import asyncio
import time

import pytest
from watcher.history import SessionHistory
from watcher.watcher import Watcher

pytestmark = [pytest.mark.slow, pytest.mark.no_db]


def test_slow_healthy_llm_completes_without_an_internal_deadline():
    w = Watcher(SessionHistory())
    w._client = object()
    w._format = "openai"
    w._model = "slow-model"

    def slow(system, messages, tools, model=None, timeout=None):
        time.sleep(0.2)
        return '{"decision":"allow","reason":"ok","severity":"low","confidence":0.9,"signals":[]}', []

    w._call_agent_llm = slow

    async def go():
        t0 = time.perf_counter()
        out = await w.evaluate("s", "bash", {"command": "ls"}, None)
        return out, time.perf_counter() - t0

    out, elapsed = asyncio.run(go())

    assert elapsed >= 0.18
    assert out["decision"] == "allow"
    assert out.get("watcher_failure") is None
