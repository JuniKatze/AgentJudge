"""Unified read model for the event ledger.

Writes remain owned by the approval, audit and review stores.  This module is
the single place that reconciles those durable facts for dashboard readers, so
the browser never has to guess which copy is authoritative.
"""

from __future__ import annotations

import base64
import binascii
import json
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from api.events import project_approval_event
from store.pg import get_pool


WINDOWS = {
    "1h": timedelta(hours=1),
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
}
_MAX_PAGE_SIZE = 500
_SOURCE_RANK = {"approval": 4, "tool": 3, "api": 2}


class AgentTraceStep(BaseModel):
    """One watcher reasoning step persisted on the review item."""

    model_config = ConfigDict(extra="allow")

    iteration: int = 0
    role: str = ""
    content: str = ""
    detail: Any = None


class LedgerEvent(BaseModel):
    """Stable event fields; protocol additions remain forward-compatible.

    The declared fields mirror what audit/store emits for both tool and api
    events, so the generated client never has to guess through an index
    signature which fields a real event carries.
    """

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    kind: Literal["tool", "api"]
    timestamp: str
    created_at: int = Field(alias="createdAt")
    host_id: str = Field(default="", alias="hostId")
    host_name: str = Field(default="", alias="hostName")
    group_id: str = Field(default="", alias="groupId")
    group_name: str = Field(default="", alias="groupName")
    session_id: str = Field(default="", alias="sessionId")
    principal: str = ""
    tool_call_id: str | None = Field(default=None, alias="toolCallId")
    tool_name: str | None = Field(default=None, alias="toolName")
    params: Any = None
    status: Literal["pending", "resolved"] | None = None
    decision: str | None = None
    decision_reason: str | None = Field(default=None, alias="decisionReason")
    decided_by: str | None = Field(default=None, alias="decidedBy")
    run_id: str | None = Field(default=None, alias="runId")
    provider: str | None = None
    model: str | None = None
    # tool-event fields emitted by audit/store.recent_tool_events
    session_source: str = Field(default="", alias="sessionSource")
    analysis: dict[str, Any] | None = None
    rule: dict[str, Any] | None = None
    rule_hit: str = Field(default="", alias="ruleHit")
    config_version: str = Field(default="", alias="configVersion")
    rule_versions: list[Any] = Field(default_factory=list, alias="ruleVersions")
    auto: bool | None = None
    duration_ms: int | None = Field(default=None, alias="durationMs")
    delivery_acknowledged: bool | None = Field(
        default=None, alias="deliveryAcknowledged",
    )
    delivery_applied: bool | None = Field(default=None, alias="deliveryApplied")
    delivery_reason: str = Field(default="", alias="deliveryReason")
    # api-event fields
    intent: str | None = None
    outcome: str | None = None


class LedgerReview(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: int
    tool_call_id: str
    host_id: str
    session_id: str
    priority: str
    state: Literal["pending", "resolved"]
    decision: str
    reason: str
    severity: str
    confidence: float
    agent_trace: list[AgentTraceStep]
    precontext: dict[str, Any]
    created_at: str
    due_at: str
    resolved_by: str
    resolution: str
    note: str
    resolved_at: str


class LedgerSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    events: list[LedgerEvent]
    reviews: list[LedgerReview]
    count: int
    available: int
    truncated: bool
    next_cursor: str | None
    range: Literal["1h", "24h", "7d"]
    since: str
    generated_at: str
    snapshot_until: str


def _event_key(event: dict) -> tuple[str, str]:
    if event.get("kind") == "tool":
        return "tool", str(event.get("toolCallId") or "")
    return "api", f"{event.get('hostId', '')}:{event.get('runId', '')}"


def _timestamp(value: object) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed
    except (TypeError, ValueError):
        return datetime.min.replace(tzinfo=timezone.utc)


def _sort_key(event: dict) -> tuple[datetime, int, int]:
    return (
        _timestamp(event.get("timestamp")),
        int(event.get("_sourceRank") or 0),
        int(event.get("createdAt") or 0),
    )


def _encode_cursor(
    event: dict, since: datetime, until: datetime, range_key: str,
) -> str:
    payload = {
        "ts": _timestamp(event.get("timestamp")).isoformat(),
        "rank": int(event.get("_sourceRank") or 0),
        "id": int(event.get("createdAt") or 0),
        "since": since.isoformat(),
        "until": until.isoformat(),
        "range": range_key,
    }
    raw = json.dumps(payload, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode_cursor(
    value: str, range_key: str,
) -> tuple[tuple[datetime, int, int], datetime, datetime]:
    if not value or len(value) > 2048:
        raise ValueError("cursor is invalid")
    try:
        padding = "=" * (-len(value) % 4)
        payload = json.loads(base64.urlsafe_b64decode(value + padding))
        if payload.get("range") != range_key:
            raise ValueError
        key = (
            _timestamp(payload["ts"]), int(payload["rank"]), int(payload["id"]),
        )
        since = _timestamp(payload["since"])
        until = _timestamp(payload["until"])
        if (
            key[1] not in _SOURCE_RANK.values()
            or since == datetime.min.replace(tzinfo=timezone.utc)
            or until == datetime.min.replace(tzinfo=timezone.utc)
            or since >= until
        ):
            raise ValueError
        return key, since, until
    except (
        ValueError, TypeError, KeyError, AttributeError, UnicodeDecodeError,
        json.JSONDecodeError, binascii.Error,
    ) as exc:
        raise ValueError("cursor is invalid") from exc


def _source_before(
    cursor_key: tuple[datetime, int, int] | None, source_rank: int,
) -> tuple[datetime, int] | None:
    if cursor_key is None:
        return None
    timestamp, cursor_rank, cursor_id = cursor_key
    if source_rank < cursor_rank:
        source_id = 2**63 - 1
    elif source_rank == cursor_rank:
        source_id = cursor_id
    else:
        source_id = 0
    return timestamp, source_id


async def load_ledger(
    state, range_key: str = "1h", limit: int = 200, cursor: str = "",
) -> dict:
    """Return one stable keyset page of reconciled events and reviews."""
    window = WINDOWS.get(range_key)
    if window is None:
        raise ValueError("range_key must be one of: 1h, 24h, 7d")
    limit = max(1, min(int(limit), _MAX_PAGE_SIZE))
    generated_at = datetime.now(timezone.utc)
    until = generated_at
    cursor_key = None
    since = generated_at - window
    if cursor:
        cursor_key, since, until = _decode_cursor(cursor, range_key)
        if (
            until > generated_at + timedelta(seconds=5)
            or since > generated_at
            or until - since > window + timedelta(minutes=5)
            # 页面上"加载更早记录"是慢节奏操作:用户可能切走标签页或暂停
            # 自动刷新后再回来翻页。宽限期必须显著长于会话内的合理翻页间隔,
            # 否则陈旧的 keyset 书签会让"加载更多"报错(前端会提示重新加载)。
            or generated_at - until > timedelta(hours=4)
        ):
            raise ValueError("cursor is expired or does not match the requested range")

    source_limit = limit + 1

    pool = await get_pool()
    async with pool.acquire() as connection:
        async with connection.transaction(isolation="repeatable_read", readonly=True):
            tool_events = await state.audit.recent_tool_events(
                since, limit=source_limit, connection=connection,
                before=_source_before(cursor_key, _SOURCE_RANK["tool"]),
                until=until,
            )
            model_events = await state.audit.recent_model_events(
                since, limit=source_limit, connection=connection,
                before=_source_before(cursor_key, _SOURCE_RANK["api"]),
                until=until,
            )
            approval_rows = await state.approval_store.list_open(
                since, until=until, limit=source_limit, connection=connection,
                before=_source_before(cursor_key, _SOURCE_RANK["approval"]),
            )
            available = await connection.fetchval(
                "SELECT "
                "(SELECT COUNT(*) FROM tool_calls "
                "  WHERE ts_at >= $1 AND ts_at <= $2) + "
                "(SELECT COUNT(*) FROM ("
                "  SELECT DISTINCT host_id, run_id FROM model_runs "
                "  WHERE phase='start' AND run_id IS NOT NULL AND run_id != '' "
                "    AND ts_at >= $1 AND ts_at <= $2"
                ") model_events) + "
                "(SELECT COUNT(*) FROM approval_states approval "
                "  WHERE approval.state=ANY($3::text[]) "
                "    AND approval.created_at >= $1 AND approval.created_at <= $2 "
                "    AND NOT EXISTS (SELECT 1 FROM tool_calls event "
                "      WHERE event.host_id=approval.host_id "
                "        AND event.tool_call_id=approval.tool_call_id))",
                since, until, ["received", "evaluating", "decided"],
            )
            candidate_tool_ids = [
                str(event.get("toolCallId") or "") for event in tool_events
            ] + [
                str(row.get("tool_call_id") or "") for row in approval_rows
            ]
            reviews = (
                await state.review_store.for_tool_calls(
                    candidate_tool_ids, connection=connection,
                )
                if getattr(state, "review_store", None) is not None
                else []
            )

    # Approval state supplies in-flight events; committed audit rows are the
    # authoritative terminal facts and deliberately replace their projection.
    reconciled: dict[tuple[str, str], dict] = {}
    for row in approval_rows:
        event = project_approval_event(row, since=since)
        if event is not None:
            event["_sourceRank"] = _SOURCE_RANK["approval"]
            reconciled[_event_key(event)] = event
    for event in tool_events:
        event["_sourceRank"] = _SOURCE_RANK["tool"]
        reconciled[_event_key(event)] = event
    for event in model_events:
        event["_sourceRank"] = _SOURCE_RANK["api"]
        reconciled[_event_key(event)] = event

    ordered = [
        event for event in reconciled.values()
        if cursor_key is None or _sort_key(event) < cursor_key
    ]
    ordered.sort(key=_sort_key, reverse=True)
    returned = ordered[:limit]
    tool_ids = {
        str(event.get("toolCallId") or "")
        for event in returned if event.get("kind") == "tool"
    }
    related_reviews = [
        review for review in reviews
        if str(review.get("tool_call_id") or "") in tool_ids
    ]
    has_more = (
        len(ordered) > limit
        or len(tool_events) >= source_limit
        or len(model_events) >= source_limit
        or len(approval_rows) >= source_limit
    )
    next_cursor = (
        _encode_cursor(returned[-1], since, until, range_key)
        if has_more and returned else None
    )
    for event in returned:
        event.pop("_sourceRank", None)
    return {
        "events": returned,
        "reviews": related_reviews,
        "count": len(returned),
        "available": int(available or 0),
        "truncated": has_more,
        "next_cursor": next_cursor,
        "range": range_key,
        "since": since.isoformat(),
        "generated_at": generated_at.isoformat(),
        "snapshot_until": until.isoformat(),
    }
