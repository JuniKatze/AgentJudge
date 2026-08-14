"""Unified read model for the event ledger.

Writes remain owned by the approval, audit and review stores.  This module is
the single place that reconciles those durable facts for dashboard readers, so
the browser never has to guess which copy is authoritative.
"""

from __future__ import annotations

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
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_MAX_PAGE_SIZE = 500
_FETCH_CAP = 50000
_SOURCE_RANK = {"approval": 4, "tool": 3, "api": 2}
_VIEWS = ("all", "pending", "resolved")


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


class LedgerSummary(BaseModel):
    """Whole-window counts, independent from the current ledger page."""

    model_config = ConfigDict(extra="forbid")

    pending_reviews: int
    resolved_reviews: int
    blocked_events: int
    model_observations: int


class LedgerTotals(BaseModel):
    """Per-view counts for the current filters, used by the tab badges."""

    model_config = ConfigDict(extra="forbid")

    all: int
    pending: int
    resolved: int


class LedgerFacets(BaseModel):
    """Distinct filter values inside the window, so dropdowns stay complete."""

    model_config = ConfigDict(extra="forbid")

    hosts: list[str]
    groups: list[str]
    sources: list[str]


class LedgerSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    events: list[LedgerEvent]
    reviews: list[LedgerReview]
    summary: LedgerSummary
    totals: LedgerTotals
    facets: LedgerFacets
    total: int
    count: int
    available: int
    range: Literal["all", "1h", "24h", "7d"]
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


def _group_of(event: dict) -> str:
    return str(event.get("groupName") or event.get("groupId") or "未分组")


def _severity_of(event: dict) -> str:
    if event.get("kind") == "api":
        return "high" if event.get("hiddenAlert") else "low"
    return str(
        (event.get("analysis") or {}).get("severity")
        or ("high" if event.get("violation") else "low")
    )


def _command_of(event: dict) -> str:
    if event.get("kind") == "api":
        return f"{event.get('provider') or ''} / {event.get('model') or ''}"
    params = event.get("params") or {}
    if isinstance(params, dict):
        return str(
            params.get("cmdline") or params.get("command")
            or params.get("path") or event.get("toolName") or ""
        )
    return str(event.get("toolName") or "")


def _actor_of(event: dict) -> str:
    if event.get("kind") == "tool":
        return str(event.get("agentId") or event.get("principal") or "未知用户")
    return str(event.get("principal") or "未知用户")


def _source_of(event: dict) -> str:
    if event.get("kind") == "api":
        return "模型观察"
    decided = str(event.get("decidedBy") or "")
    watcher = str((event.get("analysis") or {}).get("watcherDecision") or "")
    if decided == "contract" or watcher == "contract" or event.get("violation"):
        return "Skill 契约"
    if decided == "dataflow" or watcher == "dataflow":
        return "数据流策略"
    if decided in ("rules", "scanner") or watcher == "rule":
        return "确定性规则"
    if decided in ("pointer_timeout", "backend_timeout", "audit"):
        return "安全回退"
    if decided == "watcher" or watcher == "watcher":
        return "Watcher"
    return "默认策略"


def _review_state_of(event: dict, review_by_id: dict) -> str:
    if event.get("kind") == "api":
        return "not_applicable"
    review = review_by_id.get(str(event.get("toolCallId") or ""))
    return str((review or {}).get("state") or "none")


def _matches_filters(event: dict, review_by_id: dict, filters: dict) -> bool:
    """Server-side mirror of the frontend ledger filter bar."""
    if filters.get("host") and (event.get("hostName") or event.get("hostId")) != filters["host"]:
        return False
    if filters.get("group") and _group_of(event) != filters["group"]:
        return False
    if filters.get("risk") and _severity_of(event) != filters["risk"]:
        return False
    if filters.get("source") and _source_of(event) != filters["source"]:
        return False
    if filters.get("decision") and (
        event.get("kind") != "tool" or event.get("decision") != filters["decision"]
    ):
        return False
    if filters.get("review") and _review_state_of(event, review_by_id) != filters["review"]:
        return False
    if filters.get("query"):
        haystack = (
            f"{_command_of(event)} {event.get('hostName') or ''} {_group_of(event)} "
            f"{_actor_of(event)} {event.get('sessionId') or ''} "
            f"{event.get('toolCallId') if event.get('kind') == 'tool' else event.get('runId') or ''}"
        ).lower()
        if filters["query"].lower() not in haystack:
            return False
    return True


def _matches_view(event: dict, review_by_id: dict, view: str) -> bool:
    if view == "all":
        return True
    if event.get("kind") != "tool":
        return False
    review = review_by_id.get(str(event.get("toolCallId") or ""))
    return str((review or {}).get("state") or "") == view


async def load_ledger(
    state, range_key: str = "all", limit: int = 20, offset: int = 0,
    view: str = "all", host: str = "", group: str = "", risk: str = "",
    decision: str = "", review: str = "", source: str = "", query: str = "",
) -> dict:
    """Return one offset-based page of reconciled, filtered events.

    Pagination is server-side: the client sends ``limit``/``offset`` (page *
    page size) plus the active filter bar and the tab view, and receives the
    matching slice together with whole-set ``total`` and per-view ``totals``.
    Every page turn, size change or filter change therefore re-queries the
    backend - exactly what the ledger UI wants.
    """
    window = WINDOWS.get(range_key)
    if range_key != "all" and window is None:
        raise ValueError("range_key must be one of: all, 1h, 24h, 7d")
    if view not in _VIEWS:
        raise ValueError("view must be one of: all, pending, resolved")
    limit = max(1, min(int(limit), _MAX_PAGE_SIZE))
    offset = max(0, int(offset))
    generated_at = datetime.now(timezone.utc)
    until = generated_at
    since = generated_at - window if window is not None else _EPOCH

    filters = {
        "host": host.strip(), "group": group.strip(), "risk": risk.strip(),
        "decision": decision.strip(), "review": review.strip(),
        "source": source.strip(), "query": query.strip(),
    }

    pool = await get_pool()
    async with pool.acquire() as connection:
        async with connection.transaction(isolation="repeatable_read", readonly=True):
            tool_events = await state.audit.recent_tool_events(
                since, limit=_FETCH_CAP, connection=connection, until=until,
            )
            model_events = await state.audit.recent_model_events(
                since, limit=_FETCH_CAP, connection=connection, until=until,
            )
            approval_rows = await state.approval_store.list_open(
                since, until=until, limit=_FETCH_CAP, connection=connection,
            )
            counts = await connection.fetchrow(
                "WITH in_range_tool_calls AS ("
                "  SELECT host_id, tool_call_id, final_action FROM tool_calls "
                "  WHERE ts_at >= $1 AND ts_at <= $2"
                "), in_range_model_events AS ("
                "  SELECT DISTINCT host_id, run_id FROM model_runs "
                "  WHERE phase='start' AND run_id IS NOT NULL AND run_id != '' "
                "    AND ts_at >= $1 AND ts_at <= $2"
                "), in_range_open_approvals AS ("
                "  SELECT host_id, tool_call_id FROM approval_states "
                "  WHERE state=ANY($3::text[]) "
                "    AND created_at >= $1 AND created_at <= $2"
                "), in_range_review_events AS ("
                "  SELECT tool_call_id FROM in_range_tool_calls "
                "  UNION "
                "  SELECT approval.tool_call_id FROM in_range_open_approvals approval "
                "  WHERE NOT EXISTS (SELECT 1 FROM in_range_tool_calls event "
                "    WHERE event.host_id=approval.host_id "
                "      AND event.tool_call_id=approval.tool_call_id)"
                "), review_counts AS ("
                "  SELECT "
                "    COUNT(*) FILTER (WHERE review.state='pending') AS pending_reviews, "
                "    COUNT(*) FILTER (WHERE review.state='resolved') AS resolved_reviews "
                "  FROM review_items review "
                "  INNER JOIN in_range_review_events event "
                "    ON event.tool_call_id=review.tool_call_id"
                ") "
                "SELECT "
                "  (SELECT COUNT(*) FROM in_range_tool_calls) + "
                "  (SELECT COUNT(*) FROM in_range_model_events) + "
                "  (SELECT COUNT(*) FROM in_range_open_approvals approval "
                "    WHERE NOT EXISTS (SELECT 1 FROM in_range_tool_calls event "
                "      WHERE event.host_id=approval.host_id "
                "        AND event.tool_call_id=approval.tool_call_id)) AS available, "
                "  (SELECT COUNT(*) FROM in_range_tool_calls "
                "    WHERE final_action='deny') AS blocked_events, "
                "  (SELECT COUNT(*) FROM in_range_model_events) AS model_observations, "
                "  (SELECT pending_reviews FROM review_counts) AS pending_reviews, "
                "  (SELECT resolved_reviews FROM review_counts) AS resolved_reviews",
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

    ordered = sorted(reconciled.values(), key=_sort_key, reverse=True)
    review_by_id = {
        str(review.get("tool_call_id") or ""): review
        for review in reviews
    }

    matched = [
        event for event in ordered
        if _matches_filters(event, review_by_id, filters)
    ]
    totals = {
        view_name: sum(
            1 for event in matched
            if _matches_view(event, review_by_id, view_name)
        )
        for view_name in _VIEWS
    }
    visible = [
        event for event in matched
        if _matches_view(event, review_by_id, view)
    ]
    total = len(visible)
    returned = visible[offset:offset + limit]
    tool_ids = {
        str(event.get("toolCallId") or "")
        for event in returned if event.get("kind") == "tool"
    }
    related_reviews = [
        review for review in reviews
        if str(review.get("tool_call_id") or "") in tool_ids
    ]

    hosts = sorted({
        str(event.get("hostName") or event.get("hostId"))
        for event in ordered
        if event.get("hostName") or event.get("hostId")
    })
    groups = sorted({_group_of(event) for event in ordered})
    sources = sorted({_source_of(event) for event in ordered})

    for event in returned:
        event.pop("_sourceRank", None)
    return {
        "events": returned,
        "reviews": related_reviews,
        "summary": {
            "pending_reviews": int(counts["pending_reviews"] or 0),
            "resolved_reviews": int(counts["resolved_reviews"] or 0),
            "blocked_events": int(counts["blocked_events"] or 0),
            "model_observations": int(counts["model_observations"] or 0),
        },
        "totals": {
            "all": totals["all"],
            "pending": totals["pending"],
            "resolved": totals["resolved"],
        },
        "facets": {"hosts": hosts, "groups": groups, "sources": sources},
        "total": total,
        "count": len(returned),
        "available": int(counts["available"] or 0),
        "range": range_key,
        "since": since.isoformat(),
        "generated_at": generated_at.isoformat(),
        "snapshot_until": until.isoformat(),
    }
