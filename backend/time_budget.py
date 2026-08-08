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
from datetime import datetime, timezone
from typing import Any

# ── Watcher configuration (admin-facing) ───────────────────────────────────
# 方案 A：watcher 有宽裕的硬兜底（默认 5 分钟），可在前端配置；真正限制
# 资源的并发/队列/工作量控制，而不是把秒数卡得很紧。
WATCHER_CONFIG_MIN_S = 5
WATCHER_CONFIG_MAX_S = 600
WATCHER_CONFIG_DEFAULT_S = 300
WATCHER_CONCURRENCY_MIN = 1
WATCHER_CONCURRENCY_MAX = 20
WATCHER_CONCURRENCY_DEFAULT = 5

# Watcher runtime budget (effective caps, not directly configurable).
WATCHER_RUNTIME_DEFAULT_S = WATCHER_CONFIG_DEFAULT_S
WATCHER_AGENT_TIMEOUT_S = WATCHER_CONFIG_MAX_S
WATCHER_LLM_CALL_TIMEOUT_S = WATCHER_CONFIG_MAX_S
WATCHER_PROBE_TIMEOUT_S = 10.0
WATCHER_PHASE_MAX_S = 600.0

# ── Approval pipeline ──────────────────────────────────────────────────────
POINTER_ANALYSIS_MIN_MS = 1_000
POINTER_ANALYSIS_MAX_MS = 620_000
TRANSPORT_RESERVE_S = 1.0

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
    "timeout": {
        "min": WATCHER_CONFIG_MIN_S,
        "max": WATCHER_CONFIG_MAX_S,
        "default": WATCHER_CONFIG_DEFAULT_S,
    },
    "concurrency": {
        "min": WATCHER_CONCURRENCY_MIN,
        "max": WATCHER_CONCURRENCY_MAX,
        "default": WATCHER_CONCURRENCY_DEFAULT,
    },
}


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
    try:
        deadline = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return 0.0
    if deadline.tzinfo is None:
        deadline = deadline.replace(tzinfo=timezone.utc)
    return max(0.0, deadline.timestamp() - time.time() - reserve_s)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()
