"""Pure projections from durable supervision state to frontend events."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping


_ACKNOWLEDGED_DELIVERY = frozenset({
    "applied", "conflict", "rejected", "reconciled",
})
_APPLIED_DELIVERY = frozenset({"applied", "reconciled"})
_RESOLVED_STATES = frozenset({"decided", "closed", "failed"})


def project_approval_event(
    row: Mapping[str, Any], *, since: datetime,
) -> dict[str, Any] | None:
    """Build one stable UI projection, or ``None`` when it is out of range."""
    request_event = dict(row.get("request_event") or {})
    event_ts = str(request_event.get("timestamp") or row.get("created_at") or "")
    try:
        timestamp = datetime.fromisoformat(event_ts.replace("Z", "+00:00"))
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=timezone.utc)
        if timestamp < since:
            return None
    except (TypeError, ValueError):
        timestamp = since

    state = str(row.get("state") or "")
    delivery = str(row.get("delivery_status") or "")
    request_event.update({
        "kind": "tool",
        "type": "approval_projection",
        "toolCallId": row.get("tool_call_id"),
        "hostId": row.get("host_id"),
        "timestamp": event_ts,
        "status": "resolved" if state in _RESOLVED_STATES else "pending",
        "version": row.get("version"),
        "rule": row.get("rule") or request_event.get("rule"),
        "decision": row.get("outcome") or None,
        "decisionReason": row.get("reason") or None,
        "decidedBy": row.get("decided_by") or None,
        "deliveryAcknowledged": delivery in _ACKNOWLEDGED_DELIVERY,
        "deliveryApplied": delivery in _APPLIED_DELIVERY,
        "deliveryReason": row.get("reason") or "",
        "createdAt": int(row.get("ledger_id") or timestamp.timestamp() * 1000),
    })
    return request_event
