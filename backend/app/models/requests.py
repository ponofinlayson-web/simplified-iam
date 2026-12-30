"""Access requests: a person asks for an access profile, approvers decide, a technician grants.

The lifecycle is

    pending_override ──(override approved)──▶ pending ──(all rows decided)──▶ approved
    pending ──(any row rejected)──▶ rejected
    approved ──(grant task done / detected)──▶ fulfilled
    open ──(recipient / requester / admin)──▶ cancelled

A request holds one approval row per role of its route, decided **in parallel**: every row is
created at submit time and each assignee decides their own. A role whose resolved person is the
recipient or the requester is never skipped silently — the row is created ``locked`` and a
``self_approval_overrides`` row is opened for the administrators (the request waits in
``pending_override``).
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
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.mixins import TimestampMixin, utcnow

REQUEST_STATUSES = (
    "pending_override",
    "pending",
    "approved",
    "rejected",
    "cancelled",
    "fulfilled",
    "scheduled",
    "expired",
)
OPEN_REQUEST_STATUSES = ("pending_override", "pending", "approved", "scheduled")
APPROVAL_STATUSES = ("locked", "pending", "approved", "rejected", "skipped")


class AccessRequest(Base, TimestampMixin):
    """One request for one access profile, for one recipient."""

    __tablename__ = "access_requests"
    __table_args__ = (
        Index("ix_access_requests_status_source", "status", "source_id"),
        Index("ix_access_requests_identity_status", "identity_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    identity_id: Mapped[int] = mapped_column(
        ForeignKey("identities.id", ondelete="CASCADE"), nullable=False, index=True
    )
    requested_by_user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    on_behalf: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    access_profile_id: Mapped[int] = mapped_column(
        ForeignKey("access_profiles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_id: Mapped[int] = mapped_column(
        ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False, index=True)
    justification: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Phase N: the access window — ``starts_at`` defers the grant (the scheduler opens the
    # grant task at that time), ``expires_at`` auto-revokes after fulfilment.
    starts_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    fulfilment_task_id: Mapped[int | None] = mapped_column(
        ForeignKey("remediation_tasks.id", ondelete="SET NULL"), nullable=True
    )
    cancelled_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    # Phase I: the separation-of-duties conflicts a ``warn`` policy let through at submit time
    # (same shape as the 409 ``violations`` list of a ``block`` policy).
    policy_flags: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)


class AccessRequestApproval(Base, TimestampMixin):
    """One approval row per role of the route; ``assignee_identity_id = None`` = any admin."""

    __tablename__ = "access_request_approvals"
    __table_args__ = (
        UniqueConstraint(
            "request_id",
            "role",
            "assignee_identity_id",
            name="uq_access_request_approval_assignee",
        ),
        Index("ix_access_request_approvals_assignee_status", "assignee_identity_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_id: Mapped[int] = mapped_column(
        ForeignKey("access_requests.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    assignee_identity_id: Mapped[int | None] = mapped_column(
        ForeignKey("identities.id", ondelete="SET NULL"), nullable=True
    )
    # Phase N: the person whose approval authority this delegate is exercising (null when the
    # assignee is acting for themselves, not as somebody's delegate).
    delegated_from_identity_id: Mapped[int | None] = mapped_column(
        ForeignKey("identities.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False, index=True)
    skip_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    override_id: Mapped[int | None] = mapped_column(
        ForeignKey("self_approval_overrides.id", ondelete="SET NULL"), nullable=True
    )
    reassigned_from_identity_id: Mapped[int | None] = mapped_column(
        ForeignKey("identities.id", ondelete="SET NULL"), nullable=True
    )
    reassigned_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    reassigned_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    reassignment_reason: Mapped[str | None] = mapped_column(Text, nullable=True)


class AccessRequestComment(Base):
    """A note on a request by a participant (requester, approver, recipient) or an admin."""

    __tablename__ = "access_request_comments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_id: Mapped[int] = mapped_column(
        ForeignKey("access_requests.id", ondelete="CASCADE"), nullable=False, index=True
    )
    author_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    author: Mapped[str] = mapped_column(String(255), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
