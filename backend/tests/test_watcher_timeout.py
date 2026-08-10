import asyncio
import time

import pytest
from watcher.history import SessionHistory
from watcher.watcher import Watcher

pytestmark = pytest.mark.slow


def test_slow_llm_times_out_to_fail_closed_deny():
    """A watcher LLM that blocks longer than the timeout must NOT hang the
    decision — it fail-closes to deny + critical within ~timeout seconds.

    Reproduces the production hang where a reasoning model (deepseek-v4-flash,
    ~8 min/call) left tool-call cards stuck at 研判中 forever."""
    w = Watcher(SessionHistory(), timeout=1.0)   # 1.0s is the minimum floor
    w._client = object()
    w._format = "openai"
    w._model = "slow-model"

    def slow(system, messages, tools, model=None, timeout=None):
        time.sleep(4.0)        # far longer than the 1.0s timeout
        return '{"decision":"allow"}', []

    w._call_agent_llm = slow

    async def go():
        # Measure the time evaluate() takes to RETURN — in production the event
        # loop keeps running, so the orphaned thread never blocks the decision.
        t0 = time.perf_counter()
        out = await w.evaluate("s", "bash", {"command": "ls"}, None)
        return out, time.perf_counter() - t0

    out, elapsed = asyncio.run(go())

    assert elapsed < 2.5, f"evaluate hung for {elapsed:.2f}s instead of timing out"
    assert out["decision"] == "deny"
    assert out["review_priority"] == "critical"
    assert "watcher_agent_failed" in out["signals"]
