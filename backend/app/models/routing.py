"""Governance routing: who is told, and the self-approval override ledger."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.mixins import TimestampMixin

ROUTE_ROLES = ("manager", "source_owner", "technician", "administrator", "other")
OVERRIDE_STATUSES = ("pending", "approved", "rejected")
OVERRIDE_REFERENCE_TYPES = ("campaign_item", "access_request_approval")


class RoutingSettings(Base, TimestampMixin):
    """Singleton row (``id = 1``) of default routes and independence switches.

    The routes are ordered lists of :data:`ROUTE_ROLES`; the first role that resolves to
    somebody who is not the excluded person wins (see ``services.routing.resolve_route``).
    """

    __tablename__ = "routing_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    default_revoke_route: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    default_approval_route: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    default_fulfilment_route: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    default_technician_identity_id: Mapped[int | None] = mapped_column(
        ForeignKey("identities.id", ondelete="SET NULL"), nullable=True
    )
    fallback_to_admins: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    allow_self_review: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    allow_on_behalf: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    require_justification: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    max_open_per_identity: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    updated_by: Mapped[str | None] = mapped_column(String(255), nullable=True)


class SelfApprovalOverride(Base, TimestampMixin):
    """A request to let somebody decide access that is about themselves.

    One row per (reference type, reference id): the unique key keeps the ledger unambiguous,
    so a new request can only be filed once the previous one is decided.
    """

    __tablename__ = "self_approval_overrides"
    __table_args__ = (
        UniqueConstraint("reference_type", "reference_id", name="uq_self_approval_override_ref"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    reference_type: Mapped[str] = mapped_column(String(32), nullable=False)
    reference_id: Mapped[int] = mapped_column(Integer, nullable=False)
    requested_for_identity_id: Mapped[int | None] = mapped_column(
        ForeignKey("identities.id", ondelete="CASCADE"), nullable=True, index=True
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False, index=True)
    requested_by: Mapped[str] = mapped_column(String(255), nullable=False)
    decided_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    decision_note: Mapped[str | None] = mapped_column(Text, nullable=True)
