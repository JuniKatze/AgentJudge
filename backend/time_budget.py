"""Single source of truth for AgentJudge time budgets and deadlines.

This module intentionally lives at package top level (not under
``supervision``) so that ``setting`` / ``watcher`` / ``transport`` can import
it without triggering ``supervision/__init__``'s pipeline import.

Rules of thumb:
- Runtime scheduling inside a process uses ``time.monotonic()``.
- Values that cross process/API boundaries use seconds in code and
  milliseconds only at the protocol edge (``*_MS`` suffixes).
- Absolute persistence uses UTC ISO-8601 strings; ``remaining_until`` is the
  only place that converts them back to a monotonic-friendly delay.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

# ── Watcher configuration (admin-facing) ───────────────────────────────────
# Watcher uses a configurable upper bound; concurrency limits resource usage.
WATCHER_CONCURRENCY_MIN = 1
WATCHER_CONCURRENCY_MAX = 20
WATCHER_CONCURRENCY_DEFAULT = 5

# Watcher runtime budget (effective caps, not directly configurable).
WATCHER_PROBE_TIMEOUT_S = 10.0
WATCHER_OFFLINE_BUDGET_S = 58.0
WATCHER_FINALIZATION_RESERVE_S = 30.0

# ── Approval pipeline ──────────────────────────────────────────────────────
DECISION_TIMEOUT_MS = 60_000
DECISION_TIMEOUT_MIN_MS = 1_000
DECISION_DELIVERY_RESERVE_S = 2.0

# Decision delivery ACK.
ACK_TIMEOUT_S = 0.75
ACK_ATTEMPTS = 2

# Review-queue alerts to auditors (soft signals; never block decisions).
REVIEW_DIGEST_INTERVAL_S = 300
REVIEW_DIGEST_MAX_ITEMS = 20
NOTIFY_RETRY_MAX_ATTEMPTS = 3
NOTIFY_RETRY_DELAY_ATTEMPT2_S = 10.0
NOTIFY_RETRY_DELAY_ATTEMPT3_S = 3.0

# ── Transport / external calls ─────────────────────────────────────────────
BROADCAST_TIMEOUT_S = 5.0
CLUSTER_RECONNECT_BASE_S = 2.0
CLUSTER_RECONNECT_MAX_S = 30.0
CLUSTER_HEARTBEAT_S = 30.0
CLUSTER_CLIENT_TIMEOUT_S = 10.0
NOTIFY_SMTP_TIMEOUT_S = 10.0
NOTIFY_FEISHU_TIMEOUT_S = 8.0
VAULT_TIMEOUT_S = 8.0
SSO_HTTP_TIMEOUT_S = 10.0
SSO_LISTENER_TIMEOUT_S = 8.0

# ── Authentication / signed decisions ──────────────────────────────────────
SESSION_TTL_S = 12 * 60 * 60
SESSION_TTL_MIN_S = 300
LOGIN_WINDOW_S = 5 * 60
LOGIN_MAX_FAILURES = 5
OIDC_STATE_TTL_S = 10 * 60
SIGNED_TOKEN_TTL_S = 900
SIGNED_TOKEN_TTL_MIN_S = 60

# ── Rule engine / replay ───────────────────────────────────────────────────
REGEX_MATCH_TIMEOUT_S = 0.02
REPLAY_SAMPLE_LIMIT = 500
REPLAY_TIME_BUDGET_S = 2.0
REPLAY_WINDOW_DAYS = 7

# ── Audit / review SLA ─────────────────────────────────────────────────────
AUDIT_RETENTION_DAYS_DEFAULT = 90
REVIEW_SLA_SECONDS = {
    "routine": 24 * 3600,
    "urgent": 3600,
    "critical": 15 * 60,
}


WATCHER_LIMITS = {
    "concurrency": {
        "min": WATCHER_CONCURRENCY_MIN,
        "max": WATCHER_CONCURRENCY_MAX,
        "default": WATCHER_CONCURRENCY_DEFAULT,
    },
}


@dataclass(frozen=True, slots=True)
class DecisionDeadline:
    """The single monotonic deadline for one intercepted tool call.

    Pointer's absolute timestamp accounts for transport delay. The duration is
    also applied as a conservative cap, so clock skew or an older Pointer can
    never extend Backend's one-minute safety bound.
    """

    terminal_mono: float
    effective_timeout_ms: int
    deadline_at: str | None

    @classmethod
    def from_request(
        cls,
        timeout_ms: Any,
        deadline_at: Any,
        *,
        monotonic_now: float | None = None,
        wall_now: float | None = None,
    ) -> "DecisionDeadline":
        mono = time.monotonic() if monotonic_now is None else float(monotonic_now)
        wall = time.time() if wall_now is None else float(wall_now)
        requested = clamp_int(
            timeout_ms,
            DECISION_TIMEOUT_MIN_MS,
            DECISION_TIMEOUT_MS,
            DECISION_TIMEOUT_MS,
        )
        remaining_s = ms_to_s(requested)
        absolute = _parse_utc_timestamp(deadline_at)
        if absolute is not None:
            remaining_s = min(remaining_s, max(0.0, absolute - wall))
        return cls(
            terminal_mono=mono + remaining_s,
            effective_timeout_ms=max(0, s_to_ms(remaining_s)),
            deadline_at=str(deadline_at) if absolute is not None else None,
        )

    def remaining(self, *, monotonic_now: float | None = None) -> float:
        now = time.monotonic() if monotonic_now is None else float(monotonic_now)
        return max(0.0, self.terminal_mono - now)

    def work_budget(self, *, monotonic_now: float | None = None) -> float:
        return max(
            0.0,
            self.remaining(monotonic_now=monotonic_now) - DECISION_DELIVERY_RESERVE_S,
        )


def clamp_int(value: Any, low: int, high: int, default: int) -> int:
    """Parse and clamp an integer; return *default* for non-numeric input."""
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return int(default)
    return max(int(low), min(int(high), parsed))


def ms_to_s(value: float | int) -> float:
    return float(value) / 1000.0


def s_to_ms(value: float | int) -> int:
    return int(round(float(value) * 1000.0))


def remaining_until(iso: str | None, reserve_s: float = 0.0) -> float:
    """Seconds remaining until an absolute UTC deadline, with a reserve.

    This is the single wall-clock → delay conversion point.  Runtime paths
    should use it once at scheduling time and then rely on ``monotonic()``.
    """
    if not iso:
        return 0.0
    timestamp = _parse_utc_timestamp(iso)
    if timestamp is None:
        return 0.0
    return max(0.0, timestamp - time.time() - reserve_s)


def _parse_utc_timestamp(value: Any) -> float | None:
    if not value:
        return None
    try:
        deadline = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if deadline.tzinfo is None:
        deadline = deadline.replace(tzinfo=timezone.utc)
    return deadline.timestamp()


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()
