"""Recurrence math: pure table-driven tests for ``compute_next_run``."""

from __future__ import annotations

from datetime import datetime

import pytest

from app.services.recurrence import compute_next_run


@pytest.mark.parametrize(
    ("last", "recurrence", "day", "expected"),
    [
        # Weekly: same weekday, +7 days.
        (
            datetime(2026, 1, 5, 9, 0),  # Monday
            "weekly",
            None,
            datetime(2026, 1, 12, 9, 0),
        ),
        # Monthly: the recurrence day next month, clamped to 28.
        (datetime(2026, 1, 15, 8, 0), "monthly", 31, datetime(2026, 2, 28, 8, 0)),
        (datetime(2026, 1, 1, 8, 0), "monthly", 15, datetime(2026, 2, 15, 8, 0)),
        # Monthly across a year boundary.
        (datetime(2026, 12, 10, 8, 0), "monthly", 10, datetime(2027, 1, 10, 8, 0)),
        # Quarterly: three months later; the day is capped at 28 (the form's max) first.
        (datetime(2026, 1, 31, 7, 30), "quarterly", 31, datetime(2026, 4, 28, 7, 30)),
        (datetime(2026, 1, 10, 7, 30), "quarterly", 10, datetime(2026, 4, 10, 7, 30)),
        # Yearly: same month/day next year (non-leap).
        (datetime(2026, 3, 14, 12, 0), "yearly", None, datetime(2027, 3, 14, 12, 0)),
        # Yearly from Feb 29 clamps to Feb 28 in a non-leap year.
        (datetime(2024, 2, 29, 12, 0), "yearly", None, datetime(2025, 2, 28, 12, 0)),
        # None: no next run.
        (datetime(2026, 1, 1), "none", None, None),
    ],
)
def test_compute_next_run(last, recurrence, day, expected) -> None:
    assert compute_next_run(last, recurrence, day) == expected


def test_compute_next_run_is_strictly_after_last() -> None:
    last = datetime(2026, 1, 31, 23, 59)
    result = compute_next_run(last, "monthly", 31)
    assert result is not None
    assert result > last


def test_compute_next_run_rejects_unknown_recurrence() -> None:
    with pytest.raises(ValueError):
        compute_next_run(datetime(2026, 1, 1), "hourly", None)
