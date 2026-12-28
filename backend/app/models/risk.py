"""Risk signals per identity and the singleton risk settings (Phase I).

Signals are computed from data already in the database (effective access, account activity
attributes, the identity row) — no write-back anywhere. One *active* row per (identity,
signal); a signal that disappears resolves its row and keeps the history, and reappears as a
new row.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.mixins import utcnow

SIGNALS = (
    "dormant_account",
    "privileged_exposure",
    "service_account_privileged",
    "service_account_dormant",
    "leaver_with_access",
)
RISK_SEVERITIES = ("low", "medium", "high")
RISK_LEVELS = ("none", "low", "medium", "high")

DEFAULT_WEIGHTS: dict[str, int] = {
    "dormant_account": 20,
    "privileged_exposure": 20,
    "service_account_privileged": 25,
    "service_account_dormant": 15,
    "leaver_with_access": 40,
}
DEFAULT_SERVICE_PATTERNS = ["^svc", "^service[-_]", "svc$"]


class RiskSignal(Base):
    """One signal on one identity; ``resolved_at`` set keeps it as history."""

    __tablename__ = "risk_signals"
    __table_args__ = (
        # Only the *active* row is unique: a resolved row is history and a signal that comes
        # back is a new row (a plain UNIQUE would refuse the reappear).
        Index(
            "uq_risk_signals_identity_signal_active",
            "identity_id",
            "signal",
            unique=True,
            sqlite_where=text("resolved_at IS NULL"),
            postgresql_where=text("resolved_at IS NULL"),
        ),
        Index("ix_risk_signals_identity_active", "identity_id", "resolved_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    identity_id: Mapped[int] = mapped_column(
        ForeignKey("identities.id", ondelete="CASCADE"), nullable=False, index=True
    )
    signal: Mapped[str] = mapped_column(String(48), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), default="low", nullable=False)
    score: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class RiskSettings(Base):
    """Singleton tenant settings for the risk engine."""

    __tablename__ = "risk_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    dormant_after_days: Mapped[int] = mapped_column(Integer, default=90, nullable=False)
    privileged_count_threshold: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    service_account_patterns: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    weights: Mapped[dict[str, int]] = mapped_column(JSON, nullable=False)
    medium_threshold: Mapped[int] = mapped_column(Integer, default=25, nullable=False)
    high_threshold: Mapped[int] = mapped_column(Integer, default=50, nullable=False)
    enabled: Mapped[dict[str, bool]] = mapped_column(JSON, nullable=False)
    updated_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )
