"""Identity model."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.models.mixins import TimestampMixin

LIFECYCLE_STATES = ("active", "inactive", "leave", "prehire", "terminated")
ACCOUNT_TYPES = ("person", "service")
RISK_LEVELS = ("none", "low", "medium", "high")


class Identity(Base, TimestampMixin):
    """A person (or service) with a correlated set of accounts."""

    __tablename__ = "identities"
    __table_args__ = (Index("ix_identity_email", "email"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    display_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    first_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    last_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    manager_identity_id: Mapped[int | None] = mapped_column(
        ForeignKey("identities.id", ondelete="SET NULL"), nullable=True
    )
    department: Mapped[str | None] = mapped_column(String(255), nullable=True)
    title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    location: Mapped[str | None] = mapped_column(String(255), nullable=True)
    lifecycle_state: Mapped[str] = mapped_column(String(32), default="active", nullable=False)
    identity_profile_id: Mapped[int | None] = mapped_column(
        ForeignKey("identity_profiles.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # Phase H: the authoritative source whose profile supplied the attributes (provenance).
    attribute_source_id: Mapped[int | None] = mapped_column(
        ForeignKey("data_sources.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # True when an administrator set the manager by hand: sync/recompute never overwrite it.
    manager_locked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    attributes: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # Phase I: a manual flag. ``None`` = auto (the risk engine falls back to the configured
    # name patterns); ``person`` / ``service`` override the pattern (the manual flag wins).
    # Sync/recompute never overwrite it.
    account_type: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # Phase I: cached risk score (0–100), level and when it was last computed.
    risk_score: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    risk_level: Mapped[str] = mapped_column(String(16), default="none", nullable=False)
    risk_evaluated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    manager: Mapped[Identity | None] = relationship(remote_side="Identity.id", viewonly=True)
    accounts: Mapped[list[Account]] = relationship(viewonly=True, lazy="selectin")  # noqa: F821
