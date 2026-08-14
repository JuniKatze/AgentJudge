"""Response contracts for the audit/review/status boundary.

Every model carries ``extra="allow"``: an undeclared column must never be
silently dropped by response serialisation, and a declared-but-nullable field
stays ``None`` instead of breaking the endpoint.  These models are the single
contract the frontend codegen consumes; hand-written mirrors are forbidden.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from api.ledger import LedgerReview


class _Tolerant(BaseModel):
    model_config = ConfigDict(extra="allow")


# ── watcher diagnostics ──────────────────────────────────────────────────────

class SentSummary(_Tolerant):
    intent: str | None = None
    args: str = ""
    recent_calls: int = 0


class LlmCallMetric(_Tolerant):
    iteration: int
    phase: str
    latency_ms: int
    status: str
    cause: str
    error_class: str = ""
    tool_calls: int = 0
    has_text: bool = False


class ModelAttemptMetric(_Tolerant):
    model: str
    status: str
    cause: str
    latency_ms: int
    llm_calls: list[LlmCallMetric]
    llm_call_count: int
    successful_llm_calls: int
    tool_rounds: int
    tool_latency_ms: int
    detail: str = ""


class WatcherDiagnosis(_Tolerant):
    category: str
    summary: str
    queue_ms: int = 0


class DiagnosticsEntry(_Tolerant):
    id: str
    ts: str
    session_id: str
    tool_name: str
    model: str
    attempted_models: list[str]
    attempts: list[ModelAttemptMetric] = Field(default_factory=list)
    latency_ms: int | None
    queue_ms: int = 0
    outcome: str
    degradation: str
    decision: str
    severity: str
    confidence: float
    signals: list[str]
    reason: str
    error: str
    diagnosis: WatcherDiagnosis | None = None
    sent: SentSummary | None = None


class DiagnosticsView(_Tolerant):
    entries: list[DiagnosticsEntry]
    count: int


# ── review queue ─────────────────────────────────────────────────────────────

class ReviewListView(_Tolerant):
    reviews: list[LedgerReview]
    count: int
    total: int
    truncated: bool


class ReviewResolveView(_Tolerant):
    ok: bool
    review: LedgerReview | None = None


# ── approvals / notifications ────────────────────────────────────────────────

class ApprovalRow(_Tolerant):
    tool_call_id: str
    host_id: str
    state: str
    version: int | None = None
    ledger_id: int | None = None
    created_at: str | None = None
    request_event: dict[str, Any] | None = None


class ApprovalListView(_Tolerant):
    approvals: list[ApprovalRow]


class ApprovalHistoryView(_Tolerant):
    history: list[dict[str, Any]]
    reviews: list[dict[str, Any]]


class ApprovalCancelView(_Tolerant):
    ok: bool


class NotificationAttempt(_Tolerant):
    id: int | None = None
    tool_call_id: str = ""
    channel: str = ""
    status: str = ""
    ts: str = ""
    detail: str = ""


class NotificationListView(_Tolerant):
    attempts: list[NotificationAttempt]


# ── audit sessions ───────────────────────────────────────────────────────────

class AuditSessionSummary(_Tolerant):
    session_id: str
    host_id: str | None = None
    host_name: str | None = None
    agent_id: str | None = None
    system_prompt: str | None = None
    started_at: str | None = None
    ended_at: str | None = None
    tool_total: int
    denied: int
    allowed: int
    escalated: int


class AuditCall(_Tolerant):
    id: int
    session_id: str
    host_id: str | None = None
    host_name: str | None = None
    ts: str | None = None
    tool_name: str = ""
    args: str | None = None
    rule_hit: str | None = None
    watcher_decision: str | None = None
    severity: str | None = None
    confidence: float | None = None
    watcher_reason: str | None = None
    watcher_reasoning: str | None = None
    final_action: str = ""
    final_reason: str | None = None
    decided_by: str | None = None
    session_source: str | None = None
    gate_latency_ms: int | None = None
    group_id: str | None = None
    config_version: str | None = None
    review_priority: str | None = None


class SessionDetailView(_Tolerant):
    session: AuditSessionSummary
    calls: list[AuditCall]


class TraceEntry(_Tolerant):
    seq: int
    kind: str
    ts: str
    payload: dict[str, Any]


class SessionTraceView(_Tolerant):
    session_id: str
    trace: list[TraceEntry]


class SessionListView(_Tolerant):
    sessions: list[AuditSessionSummary]
    total: int = 0
    count: int = 0
    summary: dict[str, int] = {}


# ── aggregates ───────────────────────────────────────────────────────────────

class HostStat(_Tolerant):
    host_id: str
    host_name: str
    total: int
    denied: int
    allowed: int
    sessions: int


class StatsView(_Tolerant):
    total: int
    allowed: int
    denied: int
    escalated: int
    interceptionRate: float
    sessions: int
    bySeverity: dict[str, int]
    byDecidedBy: dict[str, int]
    byHost: list[HostStat]


class AlertRow(_Tolerant):
    id: int
    ts: str | None = None
    session_id: str | None = None
    host_id: str | None = None
    host_name: str | None = None
    source: str | None = None
    kind: str | None = None
    detail: str | None = None


class AlertListView(_Tolerant):
    alerts: list[AlertRow]
    total: int = 0


class RuleHitRow(_Tolerant):
    rule_id: str
    count: int


class RuleHitListView(_Tolerant):
    hits: list[RuleHitRow]


class TimeBucketRow(_Tolerant):
    bucket: str
    total: int
    denied: int
    by_rules: int
    by_watcher: int


class TimeSeriesView(_Tolerant):
    buckets: list[TimeBucketRow]


class IntegrityView(_Tolerant):
    ok: bool
    total: int
    verified: int
    brokenAt: int | None = None
    reason: str | None = None
    externalAnchored: bool = False


class BlockRow(_Tolerant):
    id: int
    ts: str | None = None
    tool_name: str = ""
    host_name: str | None = None
    decided_by: str | None = None
    final_action: str = ""
    final_reason: str | None = None
    severity: str | None = None
    rule_hit: str | None = None
    session_id: str | None = None


class BlockListView(_Tolerant):
    blocks: list[BlockRow]
    total: int = 0


# ── eval / retention ─────────────────────────────────────────────────────────

class EvalLabeled(_Tolerant):
    corpus_version: str = ""
    recall: float
    fpr: float
    n_positive: int
    n_negative: int
    ran_at: str = ""


class EvalOnline(_Tolerant):
    n_calls: int = 0
    gate_preempt_rate: float = 0.0
    session_map_success_rate: float = 0.0
    gate_latency_p50_ms: float | None = None
    gate_latency_p95_ms: float | None = None


class EvalView(_Tolerant):
    labeled: EvalLabeled | None = None
    online: EvalOnline


class RetentionStatusView(_Tolerant):
    days: int
    cutoff: str
    eligibleSessions: int
    externalAnchorConfigured: bool


class RetentionRunView(_Tolerant):
    days: int
    cutoff: str
    purgedSessions: int = 0
    sessionIds: list[str] = []
    limit: int = 0
