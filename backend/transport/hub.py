"""Browser-viewer transport: the set of connected viewer WebSockets + broadcast.

Pure transport concern — knows nothing about approvals or hosts.
Works with any WebSocket that has `send_text()` and `closed` (aiohttp, FastAPI/Starlette).
"""

import asyncio
import json
from collections import deque
from typing import Any

from log import get_logger
from time_budget import BROADCAST_TIMEOUT_S

_log = get_logger(__name__)

# Event types that build the live "conversation" (tool-call + LLM-call cards).
_REPLAYABLE = {
    "approval_request", "approval_progress", "approval_resolved",
    "llm_input", "llm_output", "model_call_ended",
}

# Max seconds to wait for a single broadcast cycle before dropping slow viewers.
_BROADCAST_TIMEOUT = BROADCAST_TIMEOUT_S


class ViewerHub:
    def __init__(self, history: int = 400):
        self._viewers: set[Any] = set()
        self._buffer: deque[dict] = deque(maxlen=history)

    def add(self, ws: Any) -> None:
        self._viewers.add(ws)

    def discard(self, ws: Any) -> None:
        self._viewers.discard(ws)

    @property
    def count(self) -> int:
        return len(self._viewers)

    def snapshot(self) -> list[dict]:
        return list(self._buffer)

    async def broadcast(self, payload: dict) -> None:
        payload = {"protocolVersion": 1, **payload}
        if payload.get("type") in _REPLAYABLE:
            if payload.get("type") in {"approval_progress", "approval_resolved"}:
                host_id = payload.get("hostId")
                tool_call_id = payload.get("toolCallId")
                self._buffer = deque((
                    event for event in self._buffer
                    if not (
                        event.get("type") == "approval_progress"
                        and event.get("hostId") == host_id
                        and event.get("toolCallId") == tool_call_id
                    )
                ), maxlen=self._buffer.maxlen)
            self._buffer.append(payload)
        text = json.dumps(payload, ensure_ascii=False)

        # aiohttp sockets expose ``closed``; FastAPI/Starlette WebSocket does
        # not.  Treat a missing attribute as potentially open and let the send
        # below decide.  Send failures are already discarded safely.
        viewers = [
            v for v in list(self._viewers)
            if not getattr(v, "closed", False)
        ]
        if not viewers:
            return

        async def _send_one(v: Any) -> Any:
            await v.send_text(text)
            return v

        try:
            results = await asyncio.wait_for(
                asyncio.gather(*(_send_one(v) for v in viewers), return_exceptions=True),
                timeout=_BROADCAST_TIMEOUT,
            )
        except asyncio.TimeoutError:
            _log.warning(f"broadcast timed out after {_BROADCAST_TIMEOUT}s — discarding {len(viewers)} viewer(s)")
            for v in viewers:
                self.discard(v)
            return

        # If any individual viewer raised, discard it so future broadcasts
        # don't stall on the same broken connection.
        for v, result in zip(viewers, results):
            if isinstance(result, BaseException):
                self.discard(v)
                _log.warning(f"discarding slow/stale viewer: {result!r}")
