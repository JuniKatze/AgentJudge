"""SessionHistory 回合边界：runId 切轮 + 跨轮摘要工具清单。"""

from watcher.history import SessionHistory


def test_note_run_closes_previous_turn_with_tools():
    h = SessionHistory()
    h.note_run("s1", "run-1")
    h.remember_call("s1", "exec", {"command": "ls /tmp"})
    h.remember_call("s1", "read", {"path": "/tmp/plan.txt"})
    h.note_run("s1", "run-2")

    assert h.recent_calls_this_turn("s1") == []
    summaries = h.turn_summaries("s1")
    assert len(summaries) == 1
    assert summaries[0]["call_count"] == 2
    assert summaries[0]["tools"] == ["exec", "read"]


def test_note_run_same_run_is_noop():
    h = SessionHistory()
    h.note_run("s1", "run-1")
    h.remember_call("s1", "exec", {"command": "ls /tmp"})
    h.note_run("s1", "run-1")
    assert h.recent_calls_this_turn("s1") != []
    assert h.turn_summaries("s1") == []


def test_intent_change_still_closes_turn():
    h = SessionHistory()
    h.set_intent("s1", "list files")
    h.remember_call("s1", "exec", {"command": "ls /tmp"})
    h.set_intent("s1", "read plan")
    assert h.recent_calls_this_turn("s1") == []
    assert h.turn_summaries("s1")[0]["call_count"] == 1
