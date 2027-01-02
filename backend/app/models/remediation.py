"""Remediation task model: every revoke becomes work for a technician."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.models.mixins import TimestampMixin

TASK_KINDS = ("remove", "grant", "review")
TASK_STATUSES = ("open", "done", "detected", "cancelled")
VERIFICATION_STATES = ("pending", "removed", "still_present")


class RemediationTask(Base, TimestampMixin):
    """One piece of access to remove (or grant) outside the system, with its evidence.

    ``route_used`` records the roles tried and why each was skipped, so an auditor can see
    *why* this person was asked. ``verification`` is set by the next sync of the source:
    ``removed`` for an open revoke whose entitlement disappeared, ``still_present`` for a revoke
    marked done while the access is still held, ``granted`` for an open grant whose entitlements
    the recipient now holds.
    """

    __tablename__ = "remediation_tasks"
    __table_args__ = (
        UniqueConstraint("campaign_item_id", name="uq_remediation_task_campaign_item"),
        Index("ix_remediation_tasks_status_source", "status", "source_id"),
        Index("ix_remediation_tasks_assignee_status", "assignee_identity_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), default="remove", nullable=False)
    campaign_id: Mapped[int | None] = mapped_column(
        ForeignKey("campaigns.id", ondelete="SET NULL"), nullable=True, index=True
    )
    campaign_item_id: Mapped[int | None] = mapped_column(
        ForeignKey("campaign_items.id", ondelete="SET NULL"), nullable=True
    )
    # Phase H run 2: a ``grant`` task fulfils one access request (unique: one task per request).
    access_request_id: Mapped[int | None] = mapped_column(
        ForeignKey("access_requests.id", ondelete="SET NULL"), nullable=True, unique=True
    )
    identity_id: Mapped[int] = mapped_column(
        ForeignKey("identities.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # ``remove`` tasks name the one entitlement to take away; a ``grant`` task carries the
    # profile's whole checklist in ``entitlements_json`` (the request's profile can have many).
    entitlement_id: Mapped[int | None] = mapped_column(
        ForeignKey("entitlements.id", ondelete="CASCADE"), nullable=True
    )
    entitlements_json: Mapped[list[Any] | None] = mapped_column(JSON, nullable=True)
    source_id: Mapped[int | None] = mapped_column(
        ForeignKey("data_sources.id", ondelete="SET NULL"), nullable=True
    )
    assignee_identity_id: Mapped[int | None] = mapped_column(
        ForeignKey("identities.id", ondelete="SET NULL"), nullable=True
    )
    route_used: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="open", nullable=False)
    decided_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    decided_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    done_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    done_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    done_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    detected_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    cancelled_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    cancel_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    verification: Mapped[str] = mapped_column(
        String(16), default="pending", nullable=False, index=True
    )
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Phase Q: outbound ITSM sync (ServiceNow / Jira). Null until the task was pushed;
    # ``external_status`` mirrors the ticket state for visibility only — the technician
    # still decides the task here.
    external_system: Mapped[str | None] = mapped_column(String(16), nullable=True)
    external_ref: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    external_status: Mapped[str | None] = mapped_column(String(64), nullable=True)
    external_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    external_synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    identity: Mapped[Identity] = relationship(  # noqa: F821
        foreign_keys=[identity_id], lazy="joined", viewonly=True
    )
    assignee: Mapped[Identity | None] = relationship(  # noqa: F821
        foreign_keys=[assignee_identity_id], lazy="joined", viewonly=True
    )
    entitlement: Mapped[Entitlement] = relationship(  # noqa: F821
        lazy="joined", viewonly=True
    )
