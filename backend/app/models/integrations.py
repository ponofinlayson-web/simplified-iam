"""Integrations (Phase Q): webhooks, API keys, syslog export, ITSM sync, ingestion, launch links.

Everything here is additive to the existing aggregates: the webhook outbox is fed by an
emission hook at the tail of ``append_audit`` (the hash chain itself is untouched), the ITSM
queue mirrors the email outbox, and the syslog cursor lives in ``integration_state`` so the
export stays a read-only walk over immutable audit ids.
"""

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
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.secrets import EncryptedText
from app.db import Base
from app.models.mixins import TimestampMixin, utcnow

WEBHOOK_EVENT_STATUSES = ("pending", "sending", "delivered", "exhausted")
ITSM_KINDS = ("servicenow", "jira")
ITSM_OPERATIONS = ("create", "close")
INGESTION_KINDS = ("entra_signins", "cloudtrail", "okta")
SYSLOG_PROTOCOLS = ("udp", "tcp")
# RFC 3164/5424 local facilities local0..local7 (16..23); 16 (local0) is the default.
SYSLOG_FACILITIES = tuple(range(16, 24))
SYSLOG_FACILITY_DEFAULT = 16  # local0

WEBHOOK_BACKOFF_MINUTES = (1, 5, 15, 60, 240)
WEBHOOK_MAX_ATTEMPTS = 12


class Webhook(Base, TimestampMixin):
    """One outbound webhook endpoint subscribed to audit-event patterns."""

    __tablename__ = "webhooks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    url: Mapped[str] = mapped_column(String(500), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # Patterns: exact audit actions ("campaign.launched"), namespace globs
    # ("campaign.*") or ["*"]. An empty list subscribes to nothing.
    events: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    secret: Mapped[str | None] = mapped_column(EncryptedText("webhooks:secret"), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Delivery bookkeeping (last successful/attempted delivery), not audited per event.
    last_delivery_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    @property
    def has_secret(self) -> bool:
        """True when a signing secret is stored (the value is never exposed)."""
        return bool(self.secret)


class WebhookEvent(Base):
    """Outbox row: one audited action queued for one webhook endpoint."""

    __tablename__ = "webhook_events"
    __table_args__ = (
        Index("ix_webhook_events_status_next", "webhook_id", "status", "next_attempt_at"),
        Index("ix_webhook_events_entry", "audit_entry_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    webhook_id: Mapped[int] = mapped_column(
        ForeignKey("webhooks.id", ondelete="CASCADE"), nullable=False
    )
    audit_entry_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class ApiKey(Base, TimestampMixin):
    """A machine principal: sha-256 of the secret, the bound user row carries the role."""

    __tablename__ = "api_keys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    # Display prefix of the secret (e.g. "sia_9f2c7a1b"); the secret itself is never stored.
    prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revoked_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    user = relationship("User", viewonly=True)


class SyslogSettings(Base, TimestampMixin):
    """Singleton row (``id = 1``) holding the audit-export syslog target."""

    __tablename__ = "syslog_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    host: Mapped[str | None] = mapped_column(String(255), nullable=True)
    port: Mapped[int] = mapped_column(Integer, default=514, nullable=False)
    protocol: Mapped[str] = mapped_column(String(8), default="udp", nullable=False)
    facility: Mapped[int] = mapped_column(Integer, default=SYSLOG_FACILITY_DEFAULT, nullable=False)
    app_name: Mapped[str] = mapped_column(String(48), default="simplified-iam", nullable=False)
    max_batch: Mapped[int] = mapped_column(Integer, default=100, nullable=False)
    source: Mapped[str] = mapped_column(String(8), default="db", nullable=False)
    updated_by: Mapped[str | None] = mapped_column(String(255), nullable=True)


class IntegrationState(Base):
    """Key/value store for integration cursors (syslog watermark, …)."""

    __tablename__ = "integration_state"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )


class ItsmConfig(Base, TimestampMixin):
    """One ITSM connection (ServiceNow or Jira) for remediation-task sync."""

    __tablename__ = "itsm_configs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    base_url: Mapped[str] = mapped_column(String(500), nullable=False)
    username: Mapped[str | None] = mapped_column(String(255), nullable=True)
    credential: Mapped[str | None] = mapped_column(
        EncryptedText("itsm_configs:credential"), nullable=True
    )
    # ServiceNow: the table API resource (default "incident"). Jira: project key + issue type.
    table: Mapped[str] = mapped_column(String(64), default="incident", nullable=False)
    project: Mapped[str | None] = mapped_column(String(64), nullable=True)
    issue_type: Mapped[str] = mapped_column(String(64), default="Task", nullable=False)
    verify_tls: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    sync_on_create: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    updated_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    last_test_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_test_ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)

    @property
    def has_credential(self) -> bool:
        """True when a credential is stored (the value is never exposed)."""
        return bool(self.credential)


class ItsmSyncQueue(Base):
    """Outbox row: one remediation-task operation to push to the ITSM system."""

    __tablename__ = "itsm_sync_queue"
    __table_args__ = (
        Index("ix_itsm_sync_queue_status_next", "config_id", "status", "next_attempt_at"),
        Index("ix_itsm_sync_queue_task", "task_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    config_id: Mapped[int] = mapped_column(
        ForeignKey("itsm_configs.id", ondelete="CASCADE"), nullable=False
    )
    task_id: Mapped[int] = mapped_column(Integer, nullable=False)
    operation: Mapped[str] = mapped_column(String(16), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class IngestionConnector(Base, TimestampMixin):
    """One inbound audit-log connector (Entra sign-ins, CloudTrail, Okta system log)."""

    __tablename__ = "ingestion_connectors"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # Non-secret connection settings (tenant/client id, region, domain, interval overrides).
    config: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    # Secret-bearing settings (client secret / AWS keys / SSWS token) as a JSON blob.
    credential: Mapped[str | None] = mapped_column(
        EncryptedText("ingestion_connectors:credential"), nullable=True
    )
    interval_minutes: Mapped[int] = mapped_column(Integer, default=15, nullable=False)
    cursor: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    last_pulled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(255), nullable=True)

    @property
    def has_credential(self) -> bool:
        """True when a credential is stored (the value is never exposed)."""
        return bool(self.credential)


class IngestedEvent(Base):
    """One normalized inbound event; deduped per connector by the vendor's event id."""

    __tablename__ = "ingested_events"
    __table_args__ = (
        UniqueConstraint("connector_id", "external_id", name="uq_ingested_external_id"),
        Index("ix_ingested_events_connector_time", "connector_id", "occurred_at"),
        Index("ix_ingested_events_actor", "actor"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    connector_id: Mapped[int] = mapped_column(
        ForeignKey("ingestion_connectors.id", ondelete="CASCADE"), nullable=False
    )
    occurred_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    external_id: Mapped[str] = mapped_column(String(255), nullable=False)
    actor: Mapped[str | None] = mapped_column(String(255), nullable=True)
    actor_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    target: Mapped[str | None] = mapped_column(String(255), nullable=True)
    attributes: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    # Best-effort correlation by email/UPN; null when no identity matches.
    identity_id: Mapped[int | None] = mapped_column(
        ForeignKey("identities.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class LaunchLink(Base, TimestampMixin):
    """A recorded deep link into a target system, launched (and so audited) from SIA."""

    __tablename__ = "launch_links"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    url: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_id: Mapped[int | None] = mapped_column(
        ForeignKey("data_sources.id", ondelete="SET NULL"), nullable=True
    )
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    launch_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_launched_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class LaunchLinkLaunch(Base):
    """One recorded launch: who opened which link, when, from where."""

    __tablename__ = "launch_link_launches"
    __table_args__ = (Index("ix_launch_link_launches_link_time", "link_id", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    link_id: Mapped[int] = mapped_column(
        ForeignKey("launch_links.id", ondelete="CASCADE"), nullable=False
    )
    launched_by: Mapped[str] = mapped_column(String(255), nullable=False)
    identity_id: Mapped[int | None] = mapped_column(
        ForeignKey("identities.id", ondelete="SET NULL"), nullable=True
    )
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
