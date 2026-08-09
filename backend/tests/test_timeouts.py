"""Central time-budget constants and wall-clock conversion helpers."""

from datetime import datetime, timedelta, timezone

from time_budget import (
    DECISION_DELIVERY_RESERVE_S,
    DECISION_TIMEOUT_MS,
    DecisionDeadline,
    WATCHER_LIMITS,
    clamp_int,
    remaining_until,
)


def test_watcher_limits_are_consistent():
    assert set(WATCHER_LIMITS) == {"concurrency"}


def test_decision_deadline_caps_legacy_long_timeout_and_reserves_delivery_once():
    deadline = DecisionDeadline.from_request(
        620_000, None, monotonic_now=100.0, wall_now=1_000.0,
    )
    assert deadline.effective_timeout_ms == DECISION_TIMEOUT_MS
    assert deadline.remaining(monotonic_now=100.0) == 60.0
    assert deadline.work_budget(monotonic_now=100.0) == 60.0 - DECISION_DELIVERY_RESERVE_S


def test_decision_deadline_honours_pointer_absolute_deadline_and_transport_delay():
    absolute = datetime.fromtimestamp(1_012.5, timezone.utc).isoformat()
    deadline = DecisionDeadline.from_request(
        60_000, absolute, monotonic_now=200.0, wall_now=1_000.0,
    )
    assert deadline.effective_timeout_ms == 12_500
    assert deadline.remaining(monotonic_now=200.0) == 12.5
    assert deadline.work_budget(monotonic_now=200.0) == 10.5


def test_expired_pointer_deadline_never_reopens_a_window():
    absolute = datetime.fromtimestamp(999.0, timezone.utc).isoformat()
    deadline = DecisionDeadline.from_request(
        60_000, absolute, monotonic_now=200.0, wall_now=1_000.0,
    )
    assert deadline.remaining(monotonic_now=200.0) == 0.0
    assert deadline.work_budget(monotonic_now=200.0) == 0.0


def test_clamp_int_parses_and_clamps():
    assert clamp_int("12", 1, 60, 10) == 12
    assert clamp_int(70, 1, 60, 10) == 60
    assert clamp_int(0, 1, 60, 10) == 1
    assert clamp_int("abc", 1, 60, 10) == 10


def test_remaining_until_parses_utc_and_applies_reserve():
    due = datetime.now(timezone.utc) + timedelta(seconds=10)
    remaining = remaining_until(due.isoformat(), reserve_s=1.0)
    assert 8.5 <= remaining <= 10.0
    assert remaining_until("", 0) == 0.0
    assert remaining_until("not-a-date", 0) == 0.0
