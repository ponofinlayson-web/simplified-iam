"""Account model and account↔entitlement junction."""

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
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.models.mixins import utcnow


class Account(Base):
    """One row per object on a source (user, service account, etc.)."""

    __tablename__ = "accounts"
    __table_args__ = (
        UniqueConstraint("source_id", "native_id", name="uq_account_source_native"),
        Index("ix_account_source_orphan", "source_id", "is_orphan"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int] = mapped_column(
        ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False, index=True
    )
    native_id: Mapped[str] = mapped_column(String(255), nullable=False)
    account_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    display_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    attributes: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_orphan: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    identity_id: Mapped[int | None] = mapped_column(
        ForeignKey("identities.id", ondelete="SET NULL"), nullable=True, index=True
    )
    first_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    entitlements: Mapped[list[Entitlement]] = relationship(  # noqa: F821
        secondary="account_entitlements", lazy="selectin", order_by="Entitlement.name"
    )
    identity: Mapped[Identity | None] = relationship(viewonly=True)  # noqa: F821


class AccountEntitlement(Base):
    """Many-to-many junction between accounts and entitlements."""

    __tablename__ = "account_entitlements"

    account_id: Mapped[int] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True
    )
    entitlement_id: Mapped[int] = mapped_column(
        ForeignKey("entitlements.id", ondelete="CASCADE"), primary_key=True
    )
