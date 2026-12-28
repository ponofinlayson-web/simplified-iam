"""Separation-of-duties policies and the violations they record (Phase I).

A policy names two **sides** of access that must never sit on one identity. Each side is a
list of members — an entitlement, an access profile (all of its entitlements) or a catalog
role (any linked entitlement). Evaluation records one ``PolicyViolation`` per (policy,
identity) with the evidence of how each side is held.
"""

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
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.models.mixins import TimestampMixin, utcnow

SEVERITIES = ("medium", "high")
ENFORCEMENTS = ("block", "warn")
MEMBER_TYPES = ("entitlement", "access_profile", "catalog_role")
VIOLATION_STATUSES = ("open", "acknowledged", "resolved")


class SodPolicy(Base, TimestampMixin):
    """Two sets of access that must never sit on one identity."""

    __tablename__ = "sod_policies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    severity: Mapped[str] = mapped_column(String(16), default="medium", nullable=False)
    enforcement: Mapped[str] = mapped_column(String(16), default="block", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    owner_identity_id: Mapped[int | None] = mapped_column(
        ForeignKey("identities.id", ondelete="SET NULL"), nullable=True
    )
    side_a: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    side_b: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    # ``None`` = every source; otherwise the ids of the sources whose access is in scope.
    source_scope: Mapped[list[int] | None] = mapped_column(JSON, nullable=True)
    # Shipped examples are inactive until an administrator activates them ("Use example").
    is_example: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    last_evaluated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    violations: Mapped[list[PolicyViolation]] = relationship(  # noqa: RUF012
        back_populates="policy", cascade="all, delete-orphan"
    )


class PolicyViolation(Base):
    """One identity holding both sides of one policy; resolved rows keep history."""

    __tablename__ = "policy_violations"
    __table_args__ = (
        UniqueConstraint("policy_id", "identity_id", name="uq_policy_violation_policy_identity"),
        Index("ix_policy_violations_status_severity", "status", "severity"),
        Index("ix_policy_violations_identity_status", "identity_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    policy_id: Mapped[int] = mapped_column(
        ForeignKey("sod_policies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    identity_id: Mapped[int] = mapped_column(
        ForeignKey("identities.id", ondelete="CASCADE"), nullable=False, index=True
    )
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    severity: Mapped[str] = mapped_column(String(16), default="medium", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="open", nullable=False)
    ack_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    ack_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    ack_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    ack_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    policy: Mapped[SodPolicy] = relationship(back_populates="violations")
