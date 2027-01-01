"""Authentication settings singleton: Microsoft Entra ID single sign-on."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.secrets import EncryptedText
from app.db import Base
from app.models.mixins import TimestampMixin

DEFAULT_SSO_ROLE = "reviewer"


class AuthSettings(Base, TimestampMixin):
    """Singleton row (``id = 1``) holding the Microsoft Entra ID single sign-on configuration.

    The client secret is write-only: the API exposes only ``has_client_secret`` and never the
    stored value. The effective SSO config resolves DB-first and falls back to the
    ``SIA_ENTRA_OIDC_*`` environment variables when no row has been saved yet.
    """

    __tablename__ = "auth_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    entra_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    entra_tenant_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    entra_client_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    entra_client_secret: Mapped[str | None] = mapped_column(
        EncryptedText("auth_settings:entra_client_secret"), nullable=True
    )
    entra_authority: Mapped[str | None] = mapped_column(String(255), nullable=True)
    entra_redirect_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    auto_provision: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    default_role: Mapped[str] = mapped_column(String(32), default=DEFAULT_SSO_ROLE, nullable=False)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
