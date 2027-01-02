"""Entitlement model."""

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
from app.models.mixins import utcnow

ENTITLEMENT_TYPES = ("group", "role", "permission", "app_role", "license")


class Entitlement(Base):
    """An access right on a source (group, role, permission, license)."""

    __tablename__ = "entitlements"
    __table_args__ = (
        UniqueConstraint("source_id", "name", name="uq_entitlement_source_name"),
        Index("ix_entitlement_source_type", "source_id", "entitlement_type"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int] = mapped_column(
        ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    entitlement_type: Mapped[str] = mapped_column(String(32), default="group", nullable=False)
    is_privileged: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    attributes: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Phase P: an editable owner for the entitlement-owner review stage. Sync never overwrites a
    # hand-set owner (``owner_locked`` mirrors ``manager_locked`` on identities).
    owner_identity_id: Mapped[int | None] = mapped_column(
        ForeignKey("identities.id", ondelete="SET NULL"), nullable=True, index=True
    )
    owner_locked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    accounts: Mapped[list] = relationship(  # noqa: RUF012
        "Account", secondary="account_entitlements", viewonly=True
    )
    owner: Mapped[Identity | None] = relationship(  # noqa: F821
        foreign_keys=[owner_identity_id], viewonly=True
    )
