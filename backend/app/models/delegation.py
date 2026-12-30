"""Approver delegation (Phase N): an approver hands their approval authority to a delegate.

A delegation is a time window during which the delegate approves *in place of* the delegator.
One active delegation exists per delegator at a time — creating a new one supersedes (ends)
the current one, so route resolution never has to pick between two. Past/``ended`` rows are
immutable (they are the audit trail).
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.mixins import TimestampMixin

DELEGATION_STATUSES = ("active", "cancelled", "ended")


class ApprovalDelegation(Base, TimestampMixin):
    """One delegation window: ``delegator`` hands their approvals to ``delegate``."""

    __tablename__ = "approval_delegations"
    __table_args__ = (
        Index("ix_approval_delegations_delegator_status", "delegator_identity_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    delegator_identity_id: Mapped[int] = mapped_column(
        ForeignKey("identities.id", ondelete="CASCADE"), nullable=False, index=True
    )
    delegate_identity_id: Mapped[int] = mapped_column(
        ForeignKey("identities.id", ondelete="CASCADE"), nullable=False
    )
    starts_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    cancelled_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_by: Mapped[str] = mapped_column(String(255), nullable=False)
