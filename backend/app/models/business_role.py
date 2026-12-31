"""Business role: a named bundle of access profiles with an owner and membership rules."""

from __future__ import annotations

from typing import Any

from sqlalchemy import JSON, Boolean, Column, ForeignKey, Integer, String, Table, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.models.mixins import TimestampMixin

business_role_access_profiles = Table(
    "business_role_access_profiles",
    Base.metadata,
    Column(
        "business_role_id",
        ForeignKey("business_roles.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "access_profile_id",
        ForeignKey("access_profiles.id", ondelete="CASCADE"),
        primary_key=True,
    ),
)

business_role_members = Table(
    "business_role_members",
    Base.metadata,
    Column(
        "business_role_id",
        ForeignKey("business_roles.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "identity_id",
        ForeignKey("identities.id", ondelete="CASCADE"),
        primary_key=True,
    ),
)


class BusinessRole(Base, TimestampMixin):
    """A named bundle of access profiles, with an owner and attribute-based membership rules.

    Membership is the union of identities that satisfy ``membership_rule`` (computed on read)
    and the identities explicitly assigned through :data:`business_role_members`.
    """

    __tablename__ = "business_roles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    owner_identity_id: Mapped[int | None] = mapped_column(
        ForeignKey("identities.id", ondelete="SET NULL"), nullable=True, index=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    birthright_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    membership_rule: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)

    access_profiles: Mapped[list[AccessProfile]] = relationship(  # noqa: F821, RUF012
        "AccessProfile", secondary=business_role_access_profiles, lazy="selectin"
    )
    members: Mapped[list[Identity]] = relationship(  # noqa: F821, RUF012
        "Identity", secondary=business_role_members, lazy="selectin"
    )
