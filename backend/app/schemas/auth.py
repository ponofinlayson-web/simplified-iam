"""Pydantic contracts for authentication, setup and users."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, EmailStr, Field

from app.core.settings import get_settings
from app.models.user import ROLES


def _password_min_length(value: str | None) -> str | None:
    """Enforce the production password policy (12+ chars in production, 8 elsewhere)."""
    if value is None:
        return None
    minimum = get_settings().password_min_length
    if len(value) < minimum:
        raise ValueError(f"Password must be at least {minimum} characters")
    return value


class LoginRequest(BaseModel):
    """Username + password login payload."""

    username: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=1, max_length=512)


class ChangePasswordRequest(BaseModel):
    """Password change payload (requires the current password)."""

    current_password: str = Field(min_length=1, max_length=512)
    new_password: Annotated[str, BeforeValidator(_password_min_length)] = Field(max_length=512)


class UserOut(BaseModel):
    """Public user representation (never includes the password hash)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    email: str | None = None
    role: str
    is_active: bool
    must_change_password: bool
    identity_id: int | None = None
    last_login_at: datetime | None = None
    created_at: datetime | None = None
    timezone: str | None = None
    language: str | None = None


class UserCreate(BaseModel):
    """Admin-created user."""

    username: str = Field(min_length=2, max_length=255, pattern=r"^[A-Za-z0-9._@-]+$")
    email: EmailStr | None = None
    password: Annotated[str, BeforeValidator(_password_min_length)] = Field(max_length=512)
    role: str = Field(default="auditor")
    must_change_password: bool = True
    identity_id: int | None = None

    def validated_role(self) -> str:
        return self.role if self.role in ROLES else "auditor"


class UserUpdate(BaseModel):
    """Partial user update."""

    email: EmailStr | None = None
    role: str | None = None
    is_active: bool | None = None
    must_change_password: bool | None = None
    password: Annotated[str | None, BeforeValidator(_password_min_length)] | None = Field(
        default=None, max_length=512
    )
    identity_id: int | None = None
    timezone: str | None = None
    language: str | None = None


class UserSelfUpdate(BaseModel):
    """The current user updating their own UI preferences (language / time zone)."""

    timezone: str | None = Field(default=None, max_length=64)
    language: str | None = Field(default=None, max_length=16)


class SetupRequest(BaseModel):
    """One-time first-run admin creation."""

    username: str = Field(min_length=2, max_length=255, pattern=r"^[A-Za-z0-9._@-]+$")
    password: Annotated[str, BeforeValidator(_password_min_length)] = Field(max_length=512)
    email: EmailStr | None = None


class SetupStatus(BaseModel):
    """Whether the instance still needs its first admin."""

    needs_setup: bool


class MessageOut(BaseModel):
    """Generic message response."""

    message: str
