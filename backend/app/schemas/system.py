"""Pydantic contracts for dashboard and settings."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class SettingsIn(BaseModel):
    """Editable application settings."""

    app_name: str = Field(min_length=1, max_length=120)
    session_lifetime_minutes: int = Field(ge=5, le=60 * 24 * 30)
    scheduler_enabled: bool
    delete_guard_percent: int = Field(ge=0, le=100)
    max_login_attempts: int = Field(ge=1, le=100)
    lockout_duration_minutes: int = Field(ge=1, le=24 * 60)


class SettingsOut(BaseModel):
    """Current application settings."""

    app_name: str
    session_lifetime_minutes: int
    scheduler_enabled: bool
    delete_guard_percent: int
    max_login_attempts: int
    lockout_duration_minutes: int
    env: str
    database_url_masked: str
    version: str
    secret_key_source: str


class KPI(BaseModel):
    """Dashboard KPI card."""

    label: str
    value: int
    hint: str = ""


class SyncDayPoint(BaseModel):
    """Per-day sync activity."""

    date: str
    runs: int = 0
    success: int = 0
    failed: int = 0


class TopEntitlement(BaseModel):
    """Top entitlement by holder count."""

    id: int
    name: str
    source: str
    holders: int
    privileged: bool


class TopAccessProfile(BaseModel):
    """Access profile ranked by holder count."""

    id: int
    name: str
    source: str
    holders: int
    entitlements: int
    is_active: bool


class CampaignHealth(BaseModel):
    """Campaign activity across the whole portfolio."""

    active: int = 0
    draft: int = 0
    completed: int = 0
    items_pending: int = 0
    items_total: int = 0
    completion_percent: float = 0
    due_soon: int = 0
    overdue: int = 0


class UpcomingCampaign(BaseModel):
    """A campaign with a due date worth surfacing on the dashboard."""

    id: int
    name: str
    status: str
    due_at: datetime | None
    reviewer: str | None
    pending: int
    completion_percent: float


class PrivilegedByVendor(BaseModel):
    """Count of privileged entitlements linked to one catalog vendor."""

    vendor_code: str
    vendor: str | None
    product: str | None
    privileged_count: int


class SchedulerJobOut(BaseModel):
    """One scheduler job's process-local run stats."""

    name: str
    last_run_at: str | None
    duration: float | None
    last_error: str | None
    holder: str | None


class SchedulerOut(BaseModel):
    """The scheduler's effective configuration and job health."""

    enabled: bool
    tick_seconds: int
    jobs: list[SchedulerJobOut]


class UpcomingReview(BaseModel):
    """A template whose next run is within the next 14 days (dashboard card)."""

    id: int
    name: str
    recurrence: str
    next_run_at: datetime | None
    reviewer_mode: str


class DashboardOut(BaseModel):
    """Dashboard payload."""

    kpis: dict[str, Any]
    sources_by_type: dict[str, int]
    sync_activity: list[SyncDayPoint]
    latest_runs: list[dict[str, Any]]
    top_entitlements: list[TopEntitlement]
    top_access_profiles: list[TopAccessProfile] = Field(default_factory=list)
    privileged_by_vendor: list[PrivilegedByVendor] = Field(default_factory=list)
    campaign_health: CampaignHealth = Field(default_factory=CampaignHealth)
    upcoming_campaigns: list[UpcomingCampaign] = Field(default_factory=list)
    uncorrelated: dict[str, Any]
    recent_audit: list[dict[str, Any]]
    # Phase I: separation-of-duties / risk counts (the compliance KPI cards).
    policy_violations: dict[str, int] = Field(default_factory=dict)
    risk: dict[str, Any] = Field(default_factory=dict)
    # Phase J: templates due in the next 14 days.
    upcoming_reviews: list[UpcomingReview] = Field(default_factory=list)
