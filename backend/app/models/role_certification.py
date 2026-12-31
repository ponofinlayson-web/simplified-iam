"""Role certification: review a business role's membership (keep or remove each member)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.models.identity import Identity
from app.models.mixins import TimestampMixin

CERTIFICATION_STATUSES = ("draft", "active", "completed", "cancelled")
CERTIFICATION_DECISIONS = ("pending", "keep", "remove")


class RoleCertification(Base, TimestampMixin):
    """One review pass over a business role's current members."""

    __tablename__ = "role_certifications"
    __table_args__ = (Index("ix_role_certifications_status", "status"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    business_role_id: Mapped[int] = mapped_column(
        ForeignKey("business_roles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="draft", nullable=False)
    reviewer_identity_id: Mapped[int | None] = mapped_column(
        ForeignKey("identities.id", ondelete="SET NULL"), nullable=True, index=True
    )
    due_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    items: Mapped[list[RoleCertificationItem]] = relationship(  # noqa: RUF012
        back_populates="certification", cascade="all, delete-orphan", lazy="selectin"
    )


class RoleCertificationItem(Base, TimestampMixin):
    """One member's certification decision (``keep`` or ``remove``)."""

    __tablename__ = "role_certification_items"
    __table_args__ = (
        UniqueConstraint("certification_id", "identity_id", name="uq_role_certification_item"),
        Index("ix_role_certification_items_pending", "certification_id", "decision"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    certification_id: Mapped[int] = mapped_column(
        ForeignKey("role_certifications.id", ondelete="CASCADE"), nullable=False, index=True
    )
    identity_id: Mapped[int] = mapped_column(
        ForeignKey("identities.id", ondelete="CASCADE"), nullable=False, index=True
    )
    decision: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(255), nullable=True)

    certification: Mapped[RoleCertification] = relationship(back_populates="items")
    identity: Mapped[Identity] = relationship(lazy="joined", viewonly=True)
