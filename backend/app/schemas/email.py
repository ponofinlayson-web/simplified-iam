"""Pydantic contracts for email settings, presets and the delivery log."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    field_validator,
    model_validator,
)
from pydantic.networks import validate_email as _validate_email

from app.models.email import DEFAULT_REMINDER_DAYS

SecurityMode = Literal["none", "starttls", "ssl"]

COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
AuthMode = Literal["none", "password", "oauth2_client"]
DevSink = Literal["none", "outbox_only"]

HEADER_VALUE_FORBIDDEN = ("cr", "lf")


def _reject_header_breaks(value: str, field: str) -> str:
    """Refuse CR/LF anywhere in a value that becomes an SMTP or mail header.

    Without this a ``from_name`` of ``Alice\r\nBcc: victim@x`` would inject a header
    (and ``envelope_from`` could split the MAIL FROM command) — a classic mail-relay bug.
    """
    if "\r" in value or "\n" in value:
        raise ValueError(f"{field} must not contain line breaks (header injection)")
    return value


class EmailSettingsIn(BaseModel):
    """Payload for ``PUT /api/email/settings`` (secrets are write-only)."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    preset: str = Field(default="custom", max_length=64)
    host: str | None = Field(default=None, max_length=255)
    port: int | None = Field(default=None, ge=1, le=65535)
    security: SecurityMode = "none"
    auth: AuthMode = "none"
    username: str | None = Field(default=None, max_length=255)
    secret: str | None = Field(default=None, max_length=4096)
    oauth2_tenant: str | None = Field(default=None, max_length=255)
    oauth2_client_id: str | None = Field(default=None, max_length=255)
    oauth2_client_secret: str | None = Field(default=None, max_length=4096)
    oauth2_scope: str | None = Field(default=None, max_length=500)
    oauth2_token_url: str | None = Field(default=None, max_length=500)
    from_email: str | None = Field(default=None, max_length=255)
    from_name: str | None = Field(default=None, max_length=120)
    reply_to: str | None = Field(default=None, max_length=255)
    envelope_from: str | None = Field(default=None, max_length=255)
    helo_hostname: str | None = Field(default=None, max_length=255)
    timeout_seconds: int = Field(default=15, ge=1, le=300)
    verify_tls: bool = True
    tls_ca_pem: str | None = Field(default=None, max_length=65536)
    headers: dict[str, str] = Field(default_factory=dict)
    dev_sink: DevSink = "none"

    @field_validator("from_email", "reply_to", "envelope_from")
    @classmethod
    def _address_allows_dev_domains(cls, value: str | None) -> str | None:
        if value is None or value == "":
            return None
        local, _, domain = value.partition("@")
        if not local or not domain or len(local) > 64 or len(domain) > 253:
            raise ValueError("not a valid email address")
        if "." not in domain:
            # Local/dev form (user@localhost, user@mailpit). Never resolvable publicly, so
            # it cannot be used to relay mail anywhere real.
            if not domain.isascii() or not all(ch.isalnum() or ch in "-_" for ch in domain):
                raise ValueError("not a valid email address")
            return value
        validated = _validate_email(value)
        return str(validated[1])

    @field_validator("host", "username", "helo_hostname", "oauth2_tenant", "oauth2_client_id")
    @classmethod
    def _no_breaks(cls, value: str | None) -> str | None:
        return _reject_header_breaks(value, "this field") if value else value

    @field_validator("from_name")
    @classmethod
    def _no_breaks_name(cls, value: str | None) -> str | None:
        return _reject_header_breaks(value, "from_name") if value else value

    @field_validator("headers")
    @classmethod
    def _headers_are_safe(cls, value: dict[str, str]) -> dict[str, str]:
        for key, text in value.items():
            if not key.strip() or ":" in key:
                raise ValueError("header names must be non-empty and cannot contain ':'")
            _reject_header_breaks(key, "header name")
            _reject_header_breaks(text, f"header {key}")
        return value

    @field_validator("tls_ca_pem")
    @classmethod
    def _pem_starts_a_block(cls, value: str | None) -> str | None:
        if value and "-----BEGIN" not in value:
            raise ValueError("tls_ca_pem must be a PEM certificate (expected -----BEGIN)")
        return value

    @model_validator(mode="after")
    def _consistent(self) -> EmailSettingsIn:
        if self.port is not None and not 1 <= self.port <= 65535:
            raise ValueError("port must be between 1 and 65535")
        if self.enabled and not self.host:
            raise ValueError("host is required to enable email")
        if self.auth == "password" and self.enabled and not self.username:
            raise ValueError("username is required for password authentication")
        if (
            self.auth == "oauth2_client"
            and self.enabled
            and not (self.oauth2_tenant and self.oauth2_client_id)
        ):
            raise ValueError("oauth2_tenant and oauth2_client_id are required for OAuth2")
        if self.preset == "custom" and self.enabled and not self.from_email:
            raise ValueError("from_email is required to enable email")
        return self


class EmailSettingsOut(BaseModel):
    """Effective email configuration (secret values are never included)."""

    enabled: bool
    preset: str
    host: str | None
    port: int | None
    security: str
    auth: str
    username: str | None
    has_secret: bool
    oauth2_tenant: str | None
    oauth2_client_id: str | None
    has_oauth2_client_secret: bool
    oauth2_scope: str | None
    oauth2_token_url: str | None
    from_email: str | None
    from_name: str | None
    reply_to: str | None
    envelope_from: str | None
    helo_hostname: str | None
    timeout_seconds: int
    verify_tls: bool
    has_tls_ca: bool
    headers: dict[str, str]
    dev_sink: str
    source: str
    verified_at: datetime | None
    updated_by: str | None
    updated_at: datetime | None
    status: str
    can_edit: bool


class PresetOut(BaseModel):
    """One provider preset: pre-filled fields plus the vendor note and doc link."""

    code: str
    label: str
    host: str | None
    port: int | None
    security: str
    auth: str
    note: str
    docs_url: str | None
    username_hint: str | None = None
    sort_order: int = 0


class TestConnectionStep(BaseModel):
    """One step of the connection diagnostic."""

    step: str
    ok: bool
    detail: str


class TestConnectionOut(BaseModel):
    """Result of ``POST /api/email/test-connection``."""

    ok: bool
    steps: list[TestConnectionStep]
    error_code: str | None = None
    message: str | None = None


class TestMessageIn(BaseModel):
    """Recipient of the admin test message."""

    to: EmailStr


class TestMessageOut(BaseModel):
    """Confirmation that the test message was queued."""

    id: int
    to: list[str]
    subject: str
    status: str
    message_id: str | None = None


class NotificationSettingsIn(BaseModel):
    """Payload for ``PUT /api/email/notification-settings``."""

    campaign_launched: bool = True
    campaign_reminder: bool = True
    campaign_overdue: bool = True
    campaign_completed: bool = True
    campaign_cancelled: bool = True
    sync_failed_alert: bool = False
    reminder_days_before: list[int] = Field(default_factory=lambda: list(DEFAULT_REMINDER_DAYS))
    overdue_escalate_to_admins: bool = True

    @field_validator("reminder_days_before")
    @classmethod
    def _days_are_sane(cls, value: list[int]) -> list[int]:
        if len(value) > 20:
            raise ValueError("reminder_days_before accepts at most 20 entries")
        for day in value:
            if not 1 <= day <= 365:
                raise ValueError("reminder days must be between 1 and 365")
        # Deduplicated, largest first: the scheduler walks the list once per campaign.
        return sorted({int(day) for day in value}, reverse=True)


class NotificationSettingsOut(BaseModel):
    """Current per-event mail toggles."""

    campaign_launched: bool
    campaign_reminder: bool
    campaign_overdue: bool
    campaign_completed: bool
    campaign_cancelled: bool
    sync_failed_alert: bool
    reminder_days_before: list[int]
    overdue_escalate_to_admins: bool


class EmailMessageOut(BaseModel):
    """One row of the delivery log."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    to: list[str]
    cc: list[str]
    subject: str
    template_key: str | None
    reference_type: str | None
    reference_id: str | None
    status: str
    skip_reason: str | None
    attempts: int
    last_error_code: str | None
    last_error: str | None
    sent_at: datetime | None
    message_id: str | None
    created_at: datetime
    last_attempt_at: datetime | None


class EmailMessageDetail(EmailMessageOut):
    """Delivery-log detail: bodies and the (redacted) render context."""

    body_text: str
    body_html: str | None
    context: dict[str, Any]


class EmailMessageList(BaseModel):
    """Paginated delivery log."""

    items: list[EmailMessageOut]
    total: int


class PumpOut(BaseModel):
    """Result of a pump run."""

    claimed: int
    sent: int
    skipped: int
    failed: int
    retried: int
    cancelled: int


class ResetOut(BaseModel):
    """Result of handing the configuration back to the environment."""

    reset: bool
    source: str


class ResendOut(BaseModel):
    """Confirmation that a message was re-queued."""

    id: int
    status: str
    attempts: int


class BrandingIn(BaseModel):
    """Optional email branding. All fields optional; empty = today's look."""

    signature: str | None = Field(default=None, max_length=255)
    logo_url: str | None = Field(default=None, max_length=500)
    logo_alt: str | None = Field(default=None, max_length=120)
    brand_color: str | None = Field(default=None, max_length=7)

    @field_validator("brand_color")
    @classmethod
    def _color(cls, value: str | None) -> str | None:
        if value is not None and not COLOR_RE.match(value):
            raise ValueError("brand_color must be a #rrggbb hex colour")
        return value

    @field_validator("logo_url")
    @classmethod
    def _logo(cls, value: str | None) -> str | None:
        if value is None:
            return value
        if "\r" in value or "\n" in value:
            raise ValueError("logo_url must not contain line breaks")
        if not value.startswith(("http://", "https://")):
            raise ValueError("logo_url must be an http(s) URL")
        return value


class BrandingOut(BaseModel):
    signature: str | None
    logo_url: str | None
    logo_alt: str | None
    brand_color: str | None
    updated_by: str | None
    updated_at: datetime | None
