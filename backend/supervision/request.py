"""Typed Pointer request boundary for the supervision core."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping

from time_budget import DECISION_TIMEOUT_MS, DecisionDeadline


@dataclass(frozen=True, slots=True)
class ToolCallRequest:
    tool_call_id: str
    tool_name: str
    params: dict[str, Any]
    run_id: str
    session_id: str
    intent: str | None
    host_name: str
    agent_id: str
    timestamp: str
    deadline: DecisionDeadline

    @classmethod
    def from_pointer(cls, payload: Mapping[str, Any]) -> "ToolCallRequest":
        tool_call_id = payload.get("toolCallId")
        if not isinstance(tool_call_id, str) or not tool_call_id.strip():
            raise ValueError("approval_request requires a non-empty toolCallId")

        raw_params = payload.get("params")
        # Malformed arguments are retained as an explicit sentinel instead of
        # being silently coerced to an empty safe-looking call.
        params = (
            dict(raw_params)
            if isinstance(raw_params, Mapping)
            else {"_malformed_params": raw_params} if raw_params is not None else {}
        )
        raw_intent = payload.get("intent")
        return cls(
            tool_call_id=tool_call_id.strip(),
            tool_name=str(payload.get("toolName") or ""),
            params=params,
            run_id=str(payload.get("runId") or ""),
            session_id=str(payload.get("sessionId") or payload.get("session_id") or ""),
            intent=str(raw_intent) if raw_intent is not None else None,
            host_name=str(payload.get("hostName") or ""),
            agent_id=str(payload.get("agentId") or payload.get("principal") or ""),
            timestamp=str(
                payload.get("timestamp") or datetime.now(timezone.utc).isoformat()
            ),
            deadline=DecisionDeadline.from_request(
                payload.get("approvalTimeoutMs", DECISION_TIMEOUT_MS),
                payload.get("deadlineAt"),
            ),
        )
