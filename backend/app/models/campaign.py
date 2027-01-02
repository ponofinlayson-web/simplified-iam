"""Certification campaign models: a campaign, its review items, and their decisions."""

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
from app.models.identity import Identity
from app.models.mixins import TimestampMixin, utcnow

CAMPAIGN_STATUSES = ("draft", "active", "completed", "cancelled")
DECISIONS = ("pending", "approved", "revoked")


class Campaign(Base, TimestampMixin):
    """A certification campaign: a reviewer, a scope, and a set of review items."""

    __tablename__ = "campaigns"
    __table_args__ = (Index("ix_campaigns_status", "status"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="draft", nullable=False)
    scope: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    reviewer_identity_id: Mapped[int | None] = mapped_column(
        ForeignKey("identities.id", ondelete="SET NULL"), nullable=True, index=True
    )
    due_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Phase H: routing overrides. ``None`` means "use the routing settings default".
    revoke_route: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    route_other_identity_id: Mapped[int | None] = mapped_column(
        ForeignKey("identities.id", ondelete="SET NULL"), nullable=True
    )
    allow_self_review: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    reminder_policy: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    # Phase J: a campaign created from a template carries its provenance and its per-campaign
    # reminder override (None = the global notification setting).
    template_id: Mapped[int | None] = mapped_column(
        ForeignKey("campaign_templates.id", ondelete="SET NULL"), nullable=True, index=True
    )
    template_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("campaign_template_runs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    reminder_days_before: Mapped[list[int] | None] = mapped_column(JSON, nullable=True)

    reviewer: Mapped[Identity | None] = relationship(  # noqa: F821
        foreign_keys=[reviewer_identity_id], viewonly=True
    )
    items: Mapped[list[CampaignItem]] = relationship(  # noqa: F821
        back_populates="campaign", cascade="all, delete-orphan", lazy="selectin"
    )
    # Phase P: ordered review stages (empty = legacy single-stage flow, byte-compatible).
    stages: Mapped[list[CampaignStage]] = relationship(  # noqa: F821
        back_populates="campaign",
        cascade="all, delete-orphan",
        order_by="CampaignStage.position",
        lazy="selectin",
    )
    signoffs: Mapped[list[CampaignSignoff]] = relationship(  # noqa: F821
        back_populates="campaign",
        cascade="all, delete-orphan",
        order_by="CampaignSignoff.signed_at",
    )
    evidence: Mapped[list[EvidenceItem]] = relationship(  # noqa: F821
        back_populates="campaign", cascade="all, delete-orphan"
    )

    @property
    def is_closed(self) -> bool:
        return self.status in ("completed", "cancelled")


class CampaignItem(Base):
    """One (identity, entitlement) pair a reviewer must approve or revoke."""

    __tablename__ = "campaign_items"
    __table_args__ = (
        UniqueConstraint("campaign_id", "identity_id", "entitlement_id", name="uq_campaign_item"),
        Index("ix_campaign_items_pending", "campaign_id", "decision"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    campaign_id: Mapped[int] = mapped_column(
        ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False, index=True
    )
    identity_id: Mapped[int] = mapped_column(
        ForeignKey("identities.id", ondelete="CASCADE"), nullable=False, index=True
    )
    entitlement_id: Mapped[int] = mapped_column(
        ForeignKey("entitlements.id", ondelete="CASCADE"), nullable=False, index=True
    )
    decision: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    # Phase H: who decides (null = the campaign reviewer), independence and reassignment trail.
    assignee_identity_id: Mapped[int | None] = mapped_column(
        ForeignKey("identities.id", ondelete="SET NULL"), nullable=True, index=True
    )
    self_review_locked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    reassigned_from_identity_id: Mapped[int | None] = mapped_column(
        ForeignKey("identities.id", ondelete="SET NULL"), nullable=True
    )
    reassigned_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    reassigned_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    reassignment_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    override_id: Mapped[int | None] = mapped_column(
        ForeignKey("self_approval_overrides.id", ondelete="SET NULL"), nullable=True
    )
    # Phase P: 1-based stage position for multi-stage campaigns (legacy campaigns stay at 1 and
    # behave exactly as before — the stage engine only engages when campaign_stages rows exist).
    current_stage: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    campaign: Mapped[Campaign] = relationship(back_populates="items")
    identity: Mapped[Identity] = relationship(
        lazy="joined", foreign_keys=[identity_id], viewonly=True
    )
    assignee: Mapped[Identity | None] = relationship(
        lazy="joined", foreign_keys=[assignee_identity_id], viewonly=True
    )
    entitlement: Mapped[Entitlement] = relationship(lazy="joined")  # noqa: F821
