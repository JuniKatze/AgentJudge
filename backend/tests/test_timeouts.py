"""Infrastructure timing constants and wall-clock conversion helpers."""

from datetime import datetime, timedelta, timezone

import pytest

from time_budget import (
    WATCHER_LIMITS,
    clamp_int,
    remaining_until,
)


pytestmark = pytest.mark.no_db


def test_watcher_limits_are_consistent():
    assert set(WATCHER_LIMITS) == {"concurrency"}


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
