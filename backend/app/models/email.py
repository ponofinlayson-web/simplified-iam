"""Email settings, notification preferences and the durable outbox."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.secrets import EncryptedText
from app.db import Base
from app.models.mixins import TimestampMixin, utcnow

EMAIL_SECURITY = ("none", "starttls", "ssl")
EMAIL_AUTH = ("none", "password", "oauth2_client")
EMAIL_DEV_SINKS = ("none", "outbox_only")
MESSAGE_STATUSES = ("pending", "sent", "failed", "cancelled", "skipped")
DEFAULT_REMINDER_DAYS = [7, 3, 1]


class EmailSettings(Base, TimestampMixin):
    """Singleton row (``id = 1``) holding one SMTP configuration.

    Secrets (``secret``, ``oauth2_client_secret``) are write-only: the API exposes only
    ``has_secret`` / ``has_oauth2_client_secret`` and never the stored value.
    """

    __tablename__ = "email_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    preset: Mapped[str] = mapped_column(String(64), default="custom", nullable=False)
    host: Mapped[str | None] = mapped_column(String(255), nullable=True)
    port: Mapped[int | None] = mapped_column(Integer, nullable=True)
    security: Mapped[str] = mapped_column(String(16), default="none", nullable=False)
    auth: Mapped[str] = mapped_column(String(24), default="none", nullable=False)
    username: Mapped[str | None] = mapped_column(String(255), nullable=True)
    secret: Mapped[str | None] = mapped_column(
        EncryptedText("email_settings:secret"), nullable=True
    )
    oauth2_tenant: Mapped[str | None] = mapped_column(String(255), nullable=True)
    oauth2_client_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    oauth2_client_secret: Mapped[str | None] = mapped_column(
        EncryptedText("email_settings:oauth2_client_secret"), nullable=True
    )
    oauth2_scope: Mapped[str | None] = mapped_column(String(500), nullable=True)
    oauth2_token_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    from_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    from_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    reply_to: Mapped[str | None] = mapped_column(String(255), nullable=True)
    envelope_from: Mapped[str | None] = mapped_column(String(255), nullable=True)
    helo_hostname: Mapped[str | None] = mapped_column(String(255), nullable=True)
    timeout_seconds: Mapped[int] = mapped_column(Integer, default=15, nullable=False)
    verify_tls: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    tls_ca_pem: Mapped[str | None] = mapped_column(Text, nullable=True)
    headers: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    dev_sink: Mapped[str] = mapped_column(String(16), default="none", nullable=False)
    source: Mapped[str] = mapped_column(String(8), default="db", nullable=False)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(255), nullable=True)

    @property
    def has_secret(self) -> bool:
        """True when a password is stored (the value is never exposed)."""
        return bool(self.secret)

    @property
    def has_oauth2_client_secret(self) -> bool:
        """True when an OAuth2 client secret is stored (the value is never exposed)."""
        return bool(self.oauth2_client_secret)


class EmailBranding(Base, TimestampMixin):
    """Optional brand look for every mail: signature, logo and accent colour (``id = 1``).

    Every field is optional; an empty/absent row degrades to the default look. The logo is an
    ``<img>`` the *recipient's* mail client fetches — the server never downloads it (so the URL
    is validated for scheme/header-injection, not fetched like an SSRF guard).
    """

    __tablename__ = "email_branding"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    signature: Mapped[str | None] = mapped_column(Text, nullable=True)
    logo_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    logo_alt: Mapped[str | None] = mapped_column(String(120), nullable=True)
    brand_color: Mapped[str | None] = mapped_column(String(7), nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(255), nullable=True)


class NotificationSettings(Base, TimestampMixin):
    """Singleton row of per-event mail toggles (``id = 1``)."""

    __tablename__ = "notification_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    campaign_launched: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    campaign_reminder: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    campaign_overdue: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    campaign_completed: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    campaign_cancelled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    sync_failed_alert: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    reminder_days_before: Mapped[list[int]] = mapped_column(
        JSON, default=lambda: list(DEFAULT_REMINDER_DAYS), nullable=False
    )
    overdue_escalate_to_admins: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class EmailMessage(Base):
    """One queued, delivered, skipped or failed message (the durable outbox)."""

    __tablename__ = "email_messages"
    __table_args__ = (
        Index("ix_email_messages_status_next", "status", "next_attempt_at"),
        Index("ix_email_messages_reference", "reference_type", "reference_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    dedupe_key: Mapped[str | None] = mapped_column(String(255), nullable=True, unique=True)
    to: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    cc: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    subject: Mapped[str] = mapped_column(String(500), nullable=False)
    body_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    body_html: Mapped[str | None] = mapped_column(Text, nullable=True)
    template_key: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    context: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    reference_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reference_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False, index=True)
    skip_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    last_error_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    message_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
