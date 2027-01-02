"""Integration schemas (Phase Q): webhooks, events, API keys, syslog, ITSM, ingestion, config."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


# ---------------------------------------------------------------- event stream / webhooks
class EventOut(BaseModel):
    id: int
    webhook_id: int
    audit_entry_id: int | None
    event_type: str
    status: str
    attempts: int
    next_attempt_at: datetime | None
    last_error: str | None
    delivered_at: datetime | None
    created_at: datetime | None
    payload: dict[str, Any] | None = None


class EventList(BaseModel):
    items: list[EventOut]
    total: int


class WebhookIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    url: str = Field(min_length=1, max_length=500)
    events: list[str] = Field(default_factory=list, description="patterns: action, domain.* or *")
    enabled: bool = True
    secret: str | None = Field(default=None, max_length=500)


class WebhookUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    url: str | None = Field(default=None, min_length=1, max_length=500)
    events: list[str] | None = None
    enabled: bool | None = None
    secret: str | None = Field(default=None, max_length=500)


class WebhookOut(BaseModel):
    id: int
    name: str
    url: str
    enabled: bool
    events: list[str]
    has_secret: bool
    created_by: str | None
    last_delivery_at: datetime | None
    last_error: str | None
    created_at: datetime | None
    updated_at: datetime | None


class WebhookCreated(BaseModel):
    id: int
    name: str
    url: str
    enabled: bool
    events: list[str]
    has_secret: bool
    created_at: datetime | None


class WebhookList(BaseModel):
    items: list[WebhookOut]
    total: int


class TestResult(BaseModel):
    ok: bool
    error: str | None = None


# ---------------------------------------------------------------- API keys
class ApiKeyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    role: str
    expires_at: datetime | None = None


class ApiKeyOut(BaseModel):
    id: int
    name: str
    prefix: str
    role: str
    username: str
    created_at: datetime | None
    expires_at: datetime | None
    revoked_at: datetime | None
    last_used_at: datetime | None


class ApiKeyCreated(ApiKeyOut):
    secret: str


class ApiKeyList(BaseModel):
    items: list[ApiKeyOut]
    total: int


# ---------------------------------------------------------------- syslog
class SyslogSettingsIn(BaseModel):
    enabled: bool = False
    host: str | None = Field(default=None, max_length=255)
    port: int = Field(default=514, ge=1, le=65535)
    protocol: str = "udp"
    facility: int = 16
    app_name: str = Field(default="simplified-iam", max_length=48)
    max_batch: int = Field(default=100, ge=1, le=1000)


class SyslogSettingsOut(SyslogSettingsIn):
    source: str = "db"
    updated_at: datetime | None = None
    cursor: int = 0


# ---------------------------------------------------------------- ITSM
class ItsmConfigIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    kind: str
    base_url: str = Field(min_length=1, max_length=500)
    username: str | None = Field(default=None, max_length=255)
    credential: str | None = Field(default=None, max_length=500)
    table: str = Field(default="incident", max_length=64)
    project: str | None = Field(default=None, max_length=64)
    issue_type: str = Field(default="Task", max_length=64)
    verify_tls: bool = True
    enabled: bool = False
    sync_on_create: bool = True


class ItsmConfigOut(BaseModel):
    id: int
    name: str
    kind: str
    base_url: str
    username: str | None
    has_credential: bool
    table: str
    project: str | None
    issue_type: str
    verify_tls: bool
    enabled: bool
    sync_on_create: bool
    last_test_at: datetime | None
    last_test_ok: bool | None
    updated_at: datetime | None


# ---------------------------------------------------------------- ingestion
class IngestionConnectorIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    kind: str
    enabled: bool = True
    config: dict[str, Any] = Field(default_factory=dict)
    credential: dict[str, Any] | None = None
    interval_minutes: int = Field(default=15, ge=5, le=1440)


class IngestionConnectorOut(BaseModel):
    id: int
    name: str
    kind: str
    enabled: bool
    config: dict[str, Any]
    has_credential: bool
    interval_minutes: int
    last_pulled_at: datetime | None
    last_error: str | None
    created_at: datetime | None
    updated_at: datetime | None


class IngestionConnectorList(BaseModel):
    items: list[IngestionConnectorOut]
    total: int


class IngestedEventOut(BaseModel):
    id: int
    connector_id: int
    connector_name: str | None = None
    occurred_at: datetime | None
    actor: str | None
    actor_ip: str | None
    action: str
    target: str | None
    attributes: dict[str, Any]
    identity_id: int | None
    created_at: datetime | None


class IngestedEventList(BaseModel):
    items: list[IngestedEventOut]
    total: int


class PullResult(BaseModel):
    fetched: int = 0
    inserted: int = 0
    duplicates: int = 0
    error: str | None = None


# ---------------------------------------------------------------- config transfer
class ConfigImportIn(BaseModel):
    schema_version: int
    data: dict[str, Any]
    dry_run: bool = True
    overwrite: bool = False


# ---------------------------------------------------------------- launch links
class LaunchLinkIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    url: str = Field(min_length=1, max_length=500)
    description: str | None = None
    source_id: int | None = None
    enabled: bool = True


class LaunchLinkOut(LaunchLinkIn):
    id: int
    created_by: str | None
    launch_count: int
    last_launched_at: datetime | None
    created_at: datetime | None
    updated_at: datetime | None


class LaunchLinkList(BaseModel):
    items: list[LaunchLinkOut]
    total: int


class LaunchResult(BaseModel):
    url: str
    launched: bool = True
