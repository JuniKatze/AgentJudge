"""Browser-viewer transport: the set of connected viewer WebSockets + broadcast.

Pure transport concern — knows nothing about approvals or hosts.
Works with any WebSocket that has `send_text()` and `closed` (aiohttp, FastAPI/Starlette).
"""

import asyncio
import json
from collections import deque
from typing import Any

# Event types that build the live "conversation" (tool-call + LLM-call cards).
_REPLAYABLE = {
    "approval_request", "approval_analysis", "approval_resolved",
    "llm_input", "llm_output", "model_call_ended",
}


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
        if payload.get("type") in _REPLAYABLE:
            self._buffer.append(payload)
        text = json.dumps(payload, ensure_ascii=False)
        await asyncio.gather(
            *(v.send_text(text) for v in list(self._viewers) if not v.closed),
            return_exceptions=True,
        )
