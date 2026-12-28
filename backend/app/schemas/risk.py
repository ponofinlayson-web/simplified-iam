"""Phase I: risk settings, signals and the identity risk summary."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

RiskLevel = Literal["none", "low", "medium", "high"]
SignalSeverity = Literal["low", "medium", "high"]
SignalName = Literal[
    "dormant_account",
    "privileged_exposure",
    "service_account_privileged",
    "service_account_dormant",
    "leaver_with_access",
]


class RiskSettingsIn(BaseModel):
    """Editable risk settings (a full replace of the singleton row)."""

    dormant_after_days: int = Field(ge=1, le=3650, default=90)
    privileged_count_threshold: int = Field(ge=1, le=1000, default=5)
    service_account_patterns: list[str] = Field(default_factory=list)
    weights: dict[str, int] = Field(default_factory=dict)
    medium_threshold: int = Field(ge=1, le=100, default=25)
    high_threshold: int = Field(ge=1, le=100, default=50)
    enabled: dict[str, bool] = Field(default_factory=dict)


class RiskSettingsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    dormant_after_days: int
    privileged_count_threshold: int
    service_account_patterns: list[str]
    weights: dict[str, int]
    medium_threshold: int
    high_threshold: int
    enabled: dict[str, bool]
    updated_by: str | None = None
    updated_at: datetime | None = None
    # Read-only defaults, so the UI can offer "reset to defaults".
    default_weights: dict[str, int] = Field(default_factory=dict)
    default_patterns: list[str] = Field(default_factory=list)
    default_thresholds: dict[str, int] = Field(default_factory=dict)
    signal_labels: dict[str, str] = Field(default_factory=dict)


class RiskSignalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int | None = None
    identity_id: int | None = None
    signal: str
    label: str | None = None
    description: str | None = None
    severity: str
    score: int
    details: dict[str, Any]
    first_seen_at: datetime | None = None
    last_seen_at: datetime | None = None
    resolved_at: datetime | None = None


class RiskIdentitySummary(BaseModel):
    id: int
    username: str
    display_name: str | None = None
    email: str | None = None
    department: str | None = None
    lifecycle_state: str | None = None
    account_type: str = "person"


class RiskIdentityOut(RiskIdentitySummary):
    risk_score: int = 0
    risk_level: str = "none"
    risk_evaluated_at: datetime | None = None
    signals: list[RiskSignalOut] = Field(default_factory=list)


class RiskList(BaseModel):
    items: list[RiskIdentityOut]
    total: int


class RiskSignalList(BaseModel):
    """The signals of one identity (identity detail drawer)."""

    items: list[RiskSignalOut]
    identity: RiskIdentityOut | None = None
    total: int


class RiskSummary(BaseModel):
    high: int
    medium: int
    low: int
    by_signal: dict[str, int]
    labels: dict[str, str] = Field(default_factory=dict)
    settings: RiskSettingsOut | None = None
    last_run_at: datetime | None = None


class RiskEvaluateIn(BaseModel):
    identity_ids: list[int] | None = None


class RiskEvaluateOut(BaseModel):
    identities_evaluated: int
    signals_opened: int
    signals_updated: int
    signals_resolved: int
