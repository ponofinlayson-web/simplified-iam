"""Pydantic contracts for campaign templates and their runs."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.campaign import CampaignScope
from app.schemas.common import NaiveUTC

ReviewerMode = Literal["fixed", "manager"]
OnDue = Literal["none", "auto_approve", "escalate"]
Recurrence = Literal["none", "weekly", "monthly", "quarterly", "yearly"]


class CampaignTemplateIn(BaseModel):
    """Create/update payload for a campaign template."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    description: str | None = None
    scope: CampaignScope = Field(default_factory=CampaignScope)
    reviewer_mode: ReviewerMode = "fixed"
    reviewer_identity_id: int | None = None
    fallback_reviewer_identity_id: int | None = None
    due_in_days: int = Field(default=14, ge=0, le=365)
    reminder_days_before: list[int] | None = None
    on_due: OnDue = "none"
    recurrence: Recurrence = "none"
    recurrence_day: int | None = None
    start_enabled: bool = True
    is_active: bool = True
    next_run_at: NaiveUTC | None = None

    @field_validator("recurrence_day")
    @classmethod
    def _day_range(cls, value: int | None) -> int | None:
        if value is not None and not 1 <= value <= 28:
            raise ValueError("recurrence_day must be between 1 and 28")
        return value

    @model_validator(mode="after")
    def _consistent(self) -> CampaignTemplateIn:
        if self.reviewer_mode == "fixed" and self.reviewer_identity_id is None:
            raise ValueError("reviewer_identity_id is required for a fixed reviewer")
        if self.recurrence in ("monthly", "quarterly") and self.recurrence_day is None:
            raise ValueError("recurrence_day is required for monthly/quarterly recurrence")
        return self


class CampaignTemplateOut(BaseModel):
    """A campaign template."""

    id: int
    name: str
    description: str | None
    scope: dict[str, Any]
    reviewer_mode: str
    reviewer_identity_id: int | None
    reviewer_name: str | None = None
    fallback_reviewer_identity_id: int | None
    fallback_reviewer_name: str | None = None
    due_in_days: int
    reminder_days_before: list[int] | None
    on_due: str
    recurrence: str
    recurrence_day: int | None
    start_enabled: bool
    is_active: bool
    next_run_at: datetime | None
    last_run_at: datetime | None
    created_by: str | None
    created_at: datetime | None
    updated_at: datetime | None


class CampaignTemplateList(BaseModel):
    """Paginated campaign templates."""

    items: list[CampaignTemplateOut]
    total: int


class CampaignTemplateRunOut(BaseModel):
    """One template run."""

    id: int
    template_id: int
    scheduled_for: datetime
    started_at: datetime | None
    finished_at: datetime | None
    status: str
    summary: dict[str, Any]


class CampaignTemplateRunList(BaseModel):
    """Paginated template runs."""

    items: list[CampaignTemplateRunOut]
    total: int
