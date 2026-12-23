"""Pydantic contracts for dashboard and settings."""

from __future__ import annotations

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


class DashboardOut(BaseModel):
    """Dashboard payload."""

    kpis: dict[str, Any]
    sources_by_type: dict[str, int]
    sync_activity: list[SyncDayPoint]
    latest_runs: list[dict[str, Any]]
    top_entitlements: list[TopEntitlement]
    uncorrelated: dict[str, Any]
    recent_audit: list[dict[str, Any]]
