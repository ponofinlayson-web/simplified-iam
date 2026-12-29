"""Pydantic contracts for scheduled reports and their runs."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.networks import validate_email as _validate_email

_TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def validate_recipient_email(value: str) -> str:
    """Validate an extra-recipient address, allowing local/dev dotless domains.

    Mirrors the email settings rule: ``user@localhost`` and ``user@mailpit`` are accepted for
    self-hosted relays, and anything with a dotted domain goes through pydantic's validator.
    """
    value = value.strip()
    local, _, domain = value.partition("@")
    if not local or not domain or len(local) > 64 or len(domain) > 253:
        raise ValueError("not a valid email address")
    if "." not in domain:
        if not domain.isascii() or not all(ch.isalnum() or ch in "-_" for ch in domain):
            raise ValueError("not a valid email address")
        return value
    validated = _validate_email(value)
    return str(validated[1])


class ReportRegistryItem(BaseModel):
    """One built-in report in the registry."""

    key: str
    name: str
    description: str


class ReportScheduleIn(BaseModel):
    """Create/update payload for a scheduled report."""

    model_config = ConfigDict(extra="forbid")

    report_key: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=255)
    cadence: Literal["daily", "weekly", "monthly"] = "daily"
    weekday: int | None = None
    day_of_month: int | None = None
    time_of_day: str = "08:00"
    recipient_user_ids: list[int] = Field(default_factory=list)
    extra_recipients: list[str] = Field(default_factory=list)
    is_active: bool = True

    @field_validator("weekday")
    @classmethod
    def _weekday_range(cls, value: int | None) -> int | None:
        if value is not None and not 0 <= value <= 6:
            raise ValueError("weekday must be between 0 and 6")
        return value

    @field_validator("day_of_month")
    @classmethod
    def _day_range(cls, value: int | None) -> int | None:
        if value is not None and not 1 <= value <= 28:
            raise ValueError("day_of_month must be between 1 and 28")
        return value

    @field_validator("time_of_day")
    @classmethod
    def _time_shape(cls, value: str) -> str:
        if not _TIME_RE.match(value):
            raise ValueError("time_of_day must be HH:MM (24-hour)")
        return value

    @field_validator("extra_recipients")
    @classmethod
    def _emails(cls, value: list[str]) -> list[str]:
        return [validate_recipient_email(item) for item in value]

    @model_validator(mode="after")
    def _cadence_fields(self) -> ReportScheduleIn:
        if self.cadence == "weekly" and self.weekday is None:
            raise ValueError("weekday is required for a weekly schedule")
        if self.cadence == "monthly" and self.day_of_month is None:
            raise ValueError("day_of_month is required for a monthly schedule")
        return self


class ReportScheduleOut(BaseModel):
    """A scheduled report."""

    id: int
    report_key: str
    name: str
    cadence: str
    weekday: int | None
    day_of_month: int | None
    time_of_day: str
    recipient_user_ids: list[int]
    extra_recipients: list[str]
    is_active: bool
    next_run_at: datetime | None
    last_run_at: datetime | None
    created_by: str | None
    created_at: datetime | None


class ReportScheduleList(BaseModel):
    """Paginated scheduled reports."""

    items: list[ReportScheduleOut]
    total: int


class ReportRunOut(BaseModel):
    """A report run (metadata; the CSV is served by the download endpoint)."""

    id: int
    report_key: str
    schedule_id: int | None
    requested_by: str | None
    scheduled_for: datetime | None
    started_at: datetime | None
    finished_at: datetime | None
    status: str
    row_count: int
    file_size: int
    error: str | None
    created_at: datetime | None


class ReportRunList(BaseModel):
    """Paginated report runs."""

    items: list[ReportRunOut]
    total: int
