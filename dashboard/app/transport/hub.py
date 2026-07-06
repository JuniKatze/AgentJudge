"""Browser-viewer transport: the set of connected viewer WebSockets + broadcast.

Replaces the module-global `viewers` set and the `broadcast` helper. This is a
pure transport concern — it knows nothing about approvals or hosts.
"""

import asyncio
import json
from collections import deque

from aiohttp import web

# Event types that build the live "conversation" (tool-call + LLM-call cards).
# These are buffered so a viewer that (re)connects — e.g. after a page refresh —
# can replay recent history instead of starting blank. host_status is NOT
# buffered: the viewer handler already re-sends each host's *current* status on
# connect, so replaying stale statuses would only cause flicker.
_REPLAYABLE = {
    "approval_request", "approval_analysis", "approval_resolved",
    "llm_input", "llm_output", "model_call_ended",
}


class ViewerHub:
    def __init__(self, history: int = 400):
        self._viewers: set[web.WebSocketResponse] = set()
        self._buffer: deque[dict] = deque(maxlen=history)

    def add(self, ws: web.WebSocketResponse) -> None:
        self._viewers.add(ws)

    def discard(self, ws: web.WebSocketResponse) -> None:
        self._viewers.discard(ws)

    @property
    def count(self) -> int:
        return len(self._viewers)

    def snapshot(self) -> list[dict]:
        """Recent replayable events, oldest→newest, for replay on (re)connect."""
        return list(self._buffer)

    async def broadcast(self, payload: dict) -> None:
        if payload.get("type") in _REPLAYABLE:
            self._buffer.append(payload)
        text = json.dumps(payload, ensure_ascii=False)
        await asyncio.gather(
            *(v.send_str(text) for v in list(self._viewers) if not v.closed),
            return_exceptions=True,
        )
