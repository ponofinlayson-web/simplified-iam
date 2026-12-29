"""Campaign template recurrence math (pure, no I/O)."""

from __future__ import annotations

import calendar
from datetime import datetime, timedelta

RECURRENCES = ("none", "weekly", "monthly", "quarterly", "yearly")

# The template form caps the day of month at 28 so a monthly/quarterly run always exists in
# every month (February has 28 or 29 days). A one-shot date on the 31st that is converted to a
# monthly recurrence is clamped here too.
MAX_RECURRENCE_DAY = 28


def compute_next_run(last: datetime, recurrence: str, day: int | None = None) -> datetime | None:
    """Return the next run instant strictly after ``last``, or None for ``none``.

    - ``weekly``: same weekday, ``last + 7 days`` (``day`` ignored).
    - ``monthly``: the recurrence day (default ``last.day``) next month, clamped to 28.
    - ``quarterly``: every three months, same day-of-month rules as monthly.
    - ``yearly``: the same month and day as ``last`` (clamped only for Feb 29).
    """
    if recurrence not in RECURRENCES:
        raise ValueError(f"Unknown recurrence {recurrence!r}")
    if recurrence == "none":
        return None
    if recurrence == "weekly":
        return last + timedelta(days=7)

    if recurrence == "yearly":
        target_day = last.day
        months = 12
    else:
        target_day = min(int(day) if day else last.day, MAX_RECURRENCE_DAY)
        months = 3 if recurrence == "quarterly" else 1

    year, month = _add_months(last.year, last.month, months)
    target_day = min(target_day, calendar.monthrange(year, month)[1])
    result = datetime(
        year, month, target_day, last.hour, last.minute, last.second, last.microsecond
    )
    if result <= last:  # defensive: never return an instant at or before ``last``
        year, month = _add_months(last.year, last.month, months * 2)
        target_day = min(target_day, calendar.monthrange(year, month)[1])
        result = datetime(
            year, month, target_day, last.hour, last.minute, last.second, last.microsecond
        )
    return result


def _add_months(year: int, month: int, months: int) -> tuple[int, int]:
    """Add ``months`` to a (year, month) pair with 1-based month normalization."""
    total = month + months
    return year + (total - 1) // 12, (total - 1) % 12 + 1
