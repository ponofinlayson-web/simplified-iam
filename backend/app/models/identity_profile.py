"""IdentityProfile model."""

from __future__ import annotations

from typing import Any

from sqlalchemy import JSON, Boolean, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.mixins import TimestampMixin

AUTH_MODES = ("local", "ldap", "entra_oidc")
TRANSFORMS = ("none", "lower", "upper", "trim")


class IdentityProfile(Base, TimestampMixin):
    """Authoritative-source-driven identity profile with attribute mappings."""

    __tablename__ = "identity_profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    source_id: Mapped[int] = mapped_column(
        ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    priority: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    auth_mode: Mapped[str] = mapped_column(String(32), default="local", nullable=False)
    auth_source_id: Mapped[int | None] = mapped_column(
        ForeignKey("data_sources.id", ondelete="SET NULL"), nullable=True
    )
    pta_username_attr: Mapped[str | None] = mapped_column(String(255), nullable=True)
    attribute_mappings: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, default=list, nullable=False
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
