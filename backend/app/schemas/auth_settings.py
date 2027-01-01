"""Pydantic contracts for Microsoft Entra single sign-on settings."""

from __future__ import annotations

import re
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.auth_settings import DEFAULT_SSO_ROLE
from app.models.user import ROLES

_URL_RE = re.compile(r"^https?://", re.IGNORECASE)


def _no_breaks(value: str | None) -> str | None:
    """Refuse CR/LF in a value that becomes a header or URL (header/URL injection)."""
    if value is None:
        return None
    if "\r" in value or "\n" in value:
        raise ValueError("must not contain line breaks")
    return value


def _blank_to_none(value: str | None) -> str | None:
    """Treat an empty string as "not set" so optional fields store NULL, not ''."""
    if value is None or value == "":
        return None
    return value


class AuthSettingsIn(BaseModel):
    """Payload for ``PUT /api/settings/auth`` (the client secret is write-only)."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    tenant_id: str | None = Field(default=None, max_length=255)
    client_id: str | None = Field(default=None, max_length=255)
    client_secret: str | None = Field(default=None, max_length=4096)
    authority: str | None = Field(default=None, max_length=255)
    redirect_url: str | None = Field(default=None, max_length=500)
    auto_provision: bool = True
    default_role: str = Field(default=DEFAULT_SSO_ROLE, max_length=32)

    @field_validator("tenant_id", "client_id", "authority", "redirect_url")
    @classmethod
    def _no_breaks(cls, value: str | None) -> str | None:
        return _blank_to_none(_no_breaks(value))

    @field_validator("authority", "redirect_url")
    @classmethod
    def _url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not _URL_RE.match(value):
            raise ValueError("must be an http(s) URL")
        return value

    @field_validator("default_role")
    @classmethod
    def _role(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in ROLES:
            raise ValueError(f"default_role must be one of {', '.join(ROLES)}")
        return normalized

    @model_validator(mode="after")
    def _consistent(self) -> AuthSettingsIn:
        if self.enabled and not (self.tenant_id and self.client_id):
            raise ValueError("tenant_id and client_id are required to enable Entra sign-in")
        return self


class AuthSettingsOut(BaseModel):
    """Effective Entra sign-in configuration (the client secret is never included)."""

    enabled: bool
    tenant_id: str | None
    client_id: str | None
    has_client_secret: bool
    authority: str | None
    redirect_url: str | None
    auto_provision: bool
    default_role: str
    source: str
    verified_at: datetime | None
    updated_by: str | None
    updated_at: datetime | None
    status: str
    can_edit: bool
    configured: bool
    authority_url: str
    redirect_uri: str


class AuthTestConnectionStep(BaseModel):
    """One step of the real IdP round-trip."""

    step: str
    ok: bool
    detail: str


class AuthTestConnectionOut(BaseModel):
    """Result of ``POST /api/settings/auth/test``."""

    ok: bool
    steps: list[AuthTestConnectionStep]
    error_code: str | None = None
    message: str | None = None
