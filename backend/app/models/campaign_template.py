"""Campaign template and template-run models (Phase J governance automation)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.mixins import TimestampMixin

REVIEWER_MODES = ("fixed", "manager")
ON_DUE_ACTIONS = ("none", "auto_approve", "escalate")
TEMPLATE_RECURRENCES = ("none", "weekly", "monthly", "quarterly", "yearly")
RUN_STATUSES = ("running", "completed", "failed")


class CampaignTemplate(Base, TimestampMixin):
    """A reusable campaign definition that starts on a schedule."""

    __tablename__ = "campaign_templates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    scope: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    reviewer_mode: Mapped[str] = mapped_column(String(16), default="fixed", nullable=False)
    reviewer_identity_id: Mapped[int | None] = mapped_column(
        ForeignKey("identities.id", ondelete="SET NULL"), nullable=True, index=True
    )
    fallback_reviewer_identity_id: Mapped[int | None] = mapped_column(
        ForeignKey("identities.id", ondelete="SET NULL"), nullable=True
    )
    due_in_days: Mapped[int] = mapped_column(Integer, default=14, nullable=False)
    reminder_days_before: Mapped[list[int] | None] = mapped_column(JSON, nullable=True)
    on_due: Mapped[str] = mapped_column(String(16), default="none", nullable=False)
    recurrence: Mapped[str] = mapped_column(String(16), default="none", nullable=False)
    recurrence_day: Mapped[int | None] = mapped_column(Integer, nullable=True)
    start_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(255), nullable=True)


class CampaignTemplateRun(Base, TimestampMixin):
    """One execution of a template (idempotent per ``(template_id, scheduled_for)``)."""

    __tablename__ = "campaign_template_runs"
    __table_args__ = (
        UniqueConstraint("template_id", "scheduled_for", name="uq_campaign_template_run_scheduled"),
        Index("ix_campaign_template_runs_template", "template_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    template_id: Mapped[int] = mapped_column(
        ForeignKey("campaign_templates.id", ondelete="CASCADE"), nullable=False
    )
    scheduled_for: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="running", nullable=False)
    summary: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
