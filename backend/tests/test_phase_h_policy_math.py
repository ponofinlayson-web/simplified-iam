"""Pure-function tests for the Phase H notification policy maths (sync; no DB)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.services import policies as policy_service


@pytest.mark.parametrize("unit", ["minutes", "hours", "days", "weeks", "months"])
def test_next_due_every_unit(unit: str):
    start = datetime(2026, 1, 31, 12, 0, tzinfo=UTC)
    expected = {
        "minutes": datetime(2026, 1, 31, 12, 5, tzinfo=UTC),
        "hours": datetime(2026, 1, 31, 17, 0, tzinfo=UTC),
        "days": datetime(2026, 2, 5, 12, 0, tzinfo=UTC),
        "weeks": datetime(2026, 3, 7, 12, 0, tzinfo=UTC),
        "months": datetime(2026, 6, 30, 12, 0, tzinfo=UTC),  # 31 Jan + 5 → 30 Jun
    }[unit]
    assert policy_service.next_due(start, 5, unit) == expected


def test_add_months_clamps_and_rolls_over():
    jan31 = datetime(2026, 1, 31, tzinfo=UTC)
    assert policy_service.add_months(jan31, 1) == datetime(2026, 2, 28, tzinfo=UTC)
    assert policy_service.add_months(jan31, 13) == datetime(2027, 2, 28, tzinfo=UTC)
    nov30 = datetime(2026, 11, 30, tzinfo=UTC)
    assert policy_service.add_months(nov30, 3) == datetime(2027, 2, 28, tzinfo=UTC)
    dec31 = datetime(2025, 12, 31, tzinfo=UTC)
    assert policy_service.add_months(dec31, 2) == datetime(2026, 2, 28, tzinfo=UTC)


def test_safe_format_placeholders():
    template = "{app_name}: {recipient_name} / {item_name} / {unknown} / {nested}"
    rendered = policy_service.safe_format(
        template,
        {"app_name": "IAM", "recipient_name": "Alex", "item_name": "{app_name}", "nested": None},
    )
    assert rendered == "IAM: Alex / app_name /  / "
    assert policy_service.safe_format("{occurrence}", {"occurrence": 3}) == "3"
    assert policy_service.safe_format("", {}) == ""
    assert policy_service.validate_subject("fine") is None
    assert policy_service.validate_subject("bad\r\nBcc: x") is not None
