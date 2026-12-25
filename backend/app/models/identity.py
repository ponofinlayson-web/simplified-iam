"""Identity model."""

from __future__ import annotations

from typing import Any

from sqlalchemy import JSON, Boolean, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.models.mixins import TimestampMixin

LIFECYCLE_STATES = ("active", "inactive", "leave", "prehire", "terminated")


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

    manager: Mapped[Identity | None] = relationship(remote_side="Identity.id", viewonly=True)
    accounts: Mapped[list[Account]] = relationship(viewonly=True, lazy="selectin")  # noqa: F821
