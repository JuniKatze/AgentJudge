"""Per-session tool-call history (moved verbatim from server.py)."""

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

    def set_intent(self, session_id: str, intent: str) -> None:
        with self._lock:
            old = self._intents.get(session_id, "")
            self._intents[session_id] = intent
            # Intent changed → close current turn, start a new one
            if intent and intent != old and session_id in self._current_turn_count:
                count = self._current_turn_count.get(session_id, 0)
                if count > 0:
                    if session_id not in self._turn_summaries:
                        self._turn_summaries[session_id] = []
                    self._turn_summaries[session_id].append({
                        "intent": old,
                        "call_count": count,
                    })
                    # Keep at most 5 previous turns
                    if len(self._turn_summaries[session_id]) > 5:
                        self._turn_summaries[session_id] = self._turn_summaries[session_id][-5:]
                self._current_turn_count[session_id] = 0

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
            # 先按当前 rounds_left 决定是否仍存活,再衰减——使旗标真正存活 decay_rounds 轮
            # (审计修复 off-by-one:旧版先减后判,实际只活 decay_rounds-1 轮)。
            fl = self._flagged.get(session_id, [])
            active = []
            for f in fl:
                if f["rounds_left"] > 0:
                    active.append(f)
                f["rounds_left"] -= 1
            self._flagged[session_id] = active
            return active
