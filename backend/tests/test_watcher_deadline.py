import asyncio
import json
import os
import threading

import pytest

from watcher.history import SessionHistory
from watcher.agent import MAX_ITERATIONS
from watcher.watcher import Watcher


pytestmark = pytest.mark.no_db


def _allow_json() -> str:
    return json.dumps({
        "decision": "allow",
        "reason": "fallback completed",
        "severity": "low",
        "confidence": 0.95,
        "signals": [],
        "drift": 0.0,
        "review_priority": "none",
        "suggested_pattern": None,
        "suggested_rule_type": None,
    })


class BlockingPrimaryWatcher(Watcher):
    def __init__(self) -> None:
        super().__init__(SessionHistory())
        self._client = object()
        self._format = "openai"
        self._model = "primary"
        self._fallback_models = ["fallback"]
        self.primary_started = threading.Event()
        self.release_primary = threading.Event()
        self.healthy_delay = float(os.environ.get("WATCHER_HEALTHY_DELAY_S", "0.1"))

    def _call_agent_llm(
        self, system_prompt, messages, tools, model=None, timeout=None,
    ):
        if model == "primary":
            self.primary_started.set()
            self.release_primary.wait(max(5.0, self.healthy_delay + 5.0))
            return _allow_json(), []
        return _allow_json(), []


async def test_slow_healthy_primary_is_not_replaced_by_fallback():
    watcher = BlockingPrimaryWatcher()
    task = asyncio.create_task(
        watcher.evaluate("session", "bash", {"command": "ls"}, None)
    )
    try:
        await asyncio.sleep(watcher.healthy_delay)
        assert watcher.primary_started.is_set()
        assert not task.done()
        watcher.release_primary.set()
        result = await task
        assert result["decision"] == "allow"
        assert result["watcher_model"] == "primary"
        assert result["watcher_attempts"] == [
            {"model": "primary", "status": "ok"},
        ]
    finally:
        watcher.release_primary.set()


async def test_bounded_queue_rejects_only_when_capacity_is_full():
    watcher = BlockingPrimaryWatcher()
    watcher._queue_limit = 1
    watcher._waiting = 1
    result = await watcher.evaluate("session", "bash", {"command": "ls"}, None)
    assert result["decision"] == "deny"
    assert result["review_priority"] == "critical"
    assert result["watcher_failure"] == "queue_full"


async def test_explicit_primary_error_switches_to_fallback():
    watcher = BlockingPrimaryWatcher()
    progress_events = []

    def call(system_prompt, messages, tools, model=None, timeout=None):
        if model == "primary":
            raise ConnectionError("provider disconnected")
        return _allow_json(), []

    watcher._call_agent_llm = call
    async def progress(update):
        progress_events.append(update)

    result = await watcher.evaluate(
        "session", "bash", {"command": "ls"}, None, progress=progress,
    )
    assert result["watcher_model"] == "fallback"
    assert result["watcher_attempts"] == [
        {"model": "primary", "status": "llm_error"},
        {"model": "fallback", "status": "ok"},
    ]
    assert any(
        event.get("phase") == "switching_model"
        and event.get("fallbackReason") == "provider_network"
        for event in progress_events
    )
    assert result["watcher_attempt_details"][0]["cause"] == "provider_network"


async def test_invalid_decision_gets_one_same_model_json_correction():
    watcher = BlockingPrimaryWatcher()
    calls = []

    def call(system_prompt, messages, tools, model=None, timeout=None):
        calls.append((model, tools))
        if len(calls) == 1:
            return json.dumps({"decision": "maybe", "reason": "ambiguous"}), []
        return _allow_json(), []

    watcher._call_agent_llm = call
    result = await watcher.evaluate(
        "session", "bash", {"command": "ls"}, None, tools=object(),
    )

    assert result["decision"] == "allow"
    assert result["watcher_model"] == "primary"
    assert [model for model, _ in calls] == ["primary", "primary"]
    assert calls[0][1] is not None
    assert calls[1][1] is None


async def test_abandoned_sync_call_uses_daemon_thread():
    watcher = BlockingPrimaryWatcher()
    task = asyncio.create_task(
        watcher.evaluate(
            "session", "bash", {"command": "ls"}, None,
        )
    )
    try:
        for _ in range(50):
            if watcher.primary_started.is_set():
                break
            await asyncio.sleep(0.01)
        assert watcher.primary_started.is_set()
        llm_threads = [
            thread for thread in threading.enumerate()
            if thread.name.startswith("watcher-llm-")
        ]
        assert llm_threads
        assert all(thread.daemon for thread in llm_threads)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        assert task.cancelled()
    finally:
        watcher.release_primary.set()
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


async def test_same_session_evaluations_are_serialized():
    watcher = BlockingPrimaryWatcher()
    calls = 0
    first_started = threading.Event()
    release_first = threading.Event()

    def call(system_prompt, messages, tools, model=None, timeout=None):
        nonlocal calls
        calls += 1
        if calls == 1:
            first_started.set()
            release_first.wait(5)
        return _allow_json(), []

    watcher._call_agent_llm = call
    first = asyncio.create_task(watcher.evaluate("same", "bash", {}, None))
    second = asyncio.create_task(watcher.evaluate("same", "bash", {}, None))
    try:
        for _ in range(50):
            if first_started.is_set():
                break
            await asyncio.sleep(0.01)
        assert first_started.is_set()
        await asyncio.sleep(0.05)
        assert calls == 1
        release_first.set()
        results = await asyncio.gather(first, second)
        assert [result["decision"] for result in results] == ["allow", "allow"]
        assert calls == 2
    finally:
        release_first.set()
        for task in (first, second):
            if not task.done():
                task.cancel()
        await asyncio.gather(first, second, return_exceptions=True)


async def test_iteration_limit_and_tool_call_dedup_bound_agent_work():
    watcher = BlockingPrimaryWatcher()
    llm_calls = 0

    def call(system_prompt, messages, tools, model=None, timeout=None):
        nonlocal llm_calls
        llm_calls += 1
        return "", [{
            "id": f"probe-{llm_calls}", "name": "probe",
            "arguments": {"target": "same"},
        }]

    class Tools:
        calls = 0

        async def dispatch(self, name, args):
            self.calls += 1
            return "ok"

    tools = Tools()
    watcher._call_agent_llm = call
    watcher._fallback_models = []
    result = await watcher.evaluate("session", "bash", {}, None, tools=tools)

    assert result["decision"] == "deny"
    assert result["watcher_failure"] == "iteration_exhausted"
    assert llm_calls == MAX_ITERATIONS
    assert tools.calls == 1
    assert result["watcher_attempt_details"][0]["cause"] == "agent_iteration_exhausted"


async def test_repeated_explicit_failures_open_the_model_circuit():
    watcher = BlockingPrimaryWatcher()
    called_models = []

    def call(system_prompt, messages, tools, model=None, timeout=None):
        called_models.append(model)
        if model == "primary":
            raise ConnectionError("provider disconnected")
        return _allow_json(), []

    watcher._call_agent_llm = call
    for index in range(3):
        result = await watcher.evaluate(f"session-{index}", "bash", {}, None)
        assert result["watcher_model"] == "fallback"

    before = len(called_models)
    result = await watcher.evaluate("session-after-circuit", "bash", {}, None)
    assert result["watcher_model"] == "fallback"
    assert called_models[before:] == ["fallback"]
