"""Central time-budget constants and wall-clock conversion helpers."""

from datetime import datetime, timedelta, timezone

from time_budget import (
    POINTER_ANALYSIS_MIN_MS,
    POINTER_ANALYSIS_MAX_MS,
    WATCHER_CONFIG_DEFAULT_S,
    WATCHER_CONFIG_MAX_S,
    WATCHER_CONFIG_MIN_S,
    WATCHER_LIMITS,
    WATCHER_PHASE_MAX_S,
    clamp_int,
    remaining_until,
)


def test_watcher_limits_are_consistent():
    limits = WATCHER_LIMITS["timeout"]
    assert limits["min"] == WATCHER_CONFIG_MIN_S
    assert limits["max"] == WATCHER_CONFIG_MAX_S
    assert limits["min"] <= limits["default"] <= limits["max"]
    assert limits["max"] == 600


def test_pointer_analysis_bounds_and_watcher_phase_are_ordered():
    assert POINTER_ANALYSIS_MIN_MS <= POINTER_ANALYSIS_MAX_MS
    # 20s pointer budget must stay above the 15s watcher phase so the
    # transport reserve still fits.
    assert POINTER_ANALYSIS_MAX_MS / 1000 > WATCHER_PHASE_MAX_S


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
