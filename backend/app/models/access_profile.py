"""AccessProfile model (bundle of entitlements from one source)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    ForeignKey,
    Integer,
    String,
    Table,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.models.mixins import TimestampMixin

if TYPE_CHECKING:
    from app.models.entitlement import Entitlement
    from app.models.identity import Identity

access_profile_entitlements = Table(
    "access_profile_entitlements",
    Base.metadata,
    Column(
        "access_profile_id",
        ForeignKey("access_profiles.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("entitlement_id", ForeignKey("entitlements.id", ondelete="CASCADE"), primary_key=True),
)

access_profile_identities = Table(
    "access_profile_identities",
    Base.metadata,
    Column(
        "access_profile_id",
        ForeignKey("access_profiles.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("identity_id", ForeignKey("identities.id", ondelete="CASCADE"), primary_key=True),
)


class AccessProfile(Base, TimestampMixin):
    """Named bundle of entitlements from a single source."""

    __tablename__ = "access_profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_id: Mapped[int] = mapped_column(
        ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False, index=True
    )
    owner_identity_id: Mapped[int | None] = mapped_column(
        ForeignKey("identities.id", ondelete="SET NULL"), nullable=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # Phase H run 2: request settings. ``approval_route = None`` inherits the default approval
    # route; ``[]`` is an explicit empty route (refused for a privileged profile).
    requestable: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    approval_route: Mapped[list[Any] | None] = mapped_column(JSON, nullable=True)
    route_other_identity_id: Mapped[int | None] = mapped_column(
        ForeignKey("identities.id", ondelete="SET NULL"), nullable=True
    )
    reminder_policy: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)

    entitlements: Mapped[list[Entitlement]] = relationship(  # noqa: RUF012
        "Entitlement", secondary=access_profile_entitlements, lazy="selectin"
    )
    identities: Mapped[list[Identity]] = relationship(  # noqa: RUF012
        "Identity", secondary=access_profile_identities, lazy="selectin"
    )
