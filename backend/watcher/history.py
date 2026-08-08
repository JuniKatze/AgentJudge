"""Per-session tool-call history with flagged-call decay and turn tracking."""

import threading
import time
from collections import deque


class SessionHistory:
    """Per-session tool-call history + flagged calls with relevance decay + turn tracking."""

    def __init__(self, max_per_session=50, max_sessions=1000, max_flagged=20, decay_rounds=5):
        self._max_per = max_per_session
        self._max_sessions = max_sessions
        self._max_flagged = max_flagged
        self._decay_rounds = decay_rounds
        self._calls: dict[str, deque[dict]] = {}
        self._intents: dict[str, str] = {}
        self._flagged: dict[str, list[dict]] = {}
        self._current_turn_count: dict[str, int] = {}     # session_id → calls in current turn
        self._turn_summaries: dict[str, list[dict]] = {}  # session_id → [{intent, call_count}]
        self._last_run: dict[str, str] = {}               # session_id → last llm_input runId
        # 事件循环内同步执行,但试运行路径可能绕过 watcher 的信号量;用锁兜底。
        self._lock = threading.RLock()

    def remember_call(self, session_id: str, tool_name: str, args: dict | None) -> None:
        with self._lock:
            if session_id not in self._calls:
                if len(self._calls) >= self._max_sessions:
                    oldest = next(iter(self._calls))
                    self._calls.pop(oldest, None)
                    self._intents.pop(oldest, None)
                    self._flagged.pop(oldest, None)
                    self._turn_summaries.pop(oldest, None)
                    self._current_turn_count.pop(oldest, None)
                self._calls[session_id] = deque(maxlen=self._max_per)
            cmd = ""
            if isinstance(args, dict):
                cmd = str(args.get("command") or args.get("url") or str(args)[:500])
            elif args is not None:
                cmd = str(args)[:500]
            self._calls[session_id].append({
                "tool_name": tool_name,
                "args": cmd,
                "ts": time.time(),
            })
            self._current_turn_count[session_id] = self._current_turn_count.get(session_id, 0) + 1

    def _close_turn_locked(self, session_id: str) -> None:
        """把当前回合的调用折叠进 turn_summaries 并清零计数（调用方持锁）。"""
        count = self._current_turn_count.get(session_id, 0)
        if count <= 0:
            return
        calls = list(self._calls.get(session_id, []))[-count:]
        if session_id not in self._turn_summaries:
            self._turn_summaries[session_id] = []
        self._turn_summaries[session_id].append({
            "intent": self._intents.get(session_id, ""),
            "call_count": count,
            "tools": [str(c.get("tool_name", "")) for c in calls][:20],
        })
        # Keep at most 5 previous turns
        if len(self._turn_summaries[session_id]) > 5:
            self._turn_summaries[session_id] = self._turn_summaries[session_id][-5:]
        self._current_turn_count[session_id] = 0

    def set_intent(self, session_id: str, intent: str) -> None:
        with self._lock:
            old = self._intents.get(session_id, "")
            if intent and intent != old:
                self._close_turn_locked(session_id)
            self._intents[session_id] = intent

    def note_run(self, session_id: str, run_id: str) -> None:
        """llm_input 到达：runId 变化即视为新用户回合，关闭上一回合。

        不依赖 intent 字符串是否变化，修复 intent 缺失时回合永不切换的问题。
        """
        with self._lock:
            if self._last_run.get(session_id) == run_id:
                return
            self._last_run[session_id] = run_id
            self._close_turn_locked(session_id)
    def recent_calls_this_turn(self, session_id: str, n: int = 10) -> list[dict]:
        """Return only calls from the current turn (since last intent change)."""
        d = self._calls.get(session_id)
        if not d:
            return []
        turn_count = self._current_turn_count.get(session_id, 0)
        if turn_count == 0:
            return []
        return list(d)[-min(turn_count, n):]

    def stated_intent(self, session_id: str) -> str:
        return self._intents.get(session_id, "")

    def turn_summaries(self, session_id: str) -> list[dict]:
        """Return compressed summaries of previous turns for this session."""
        return self._turn_summaries.get(session_id, [])

    def add_flagged(self, session_id: str, tool_name: str, args: str, reason: str, severity: str) -> None:
        with self._lock:
            if session_id not in self._flagged:
                self._flagged[session_id] = []
            self._flagged[session_id].append({
                "tool_name": tool_name,
                "args": args[:500],
                "reason": reason[:300],
                "severity": severity,
                "rounds_left": self._decay_rounds,
                "ts": time.time(),
            })
            if len(self._flagged[session_id]) > self._max_flagged:
                self._flagged[session_id] = self._flagged[session_id][-self._max_flagged:]

    def decay_flagged(self, session_id: str) -> list[dict]:
        with self._lock:
            # 先按当前 rounds_left 决定是否仍存活,再衰减——若先减后判,
            # 旗标实际只会存活 decay_rounds-1 轮。
            fl = self._flagged.get(session_id, [])
            active = []
            for f in fl:
                if f["rounds_left"] > 0:
                    active.append(f)
                f["rounds_left"] -= 1
            self._flagged[session_id] = active
            return active
