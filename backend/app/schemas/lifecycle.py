"""Lifecycle event + identity timeline schemas (Phase L)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel


class LifecycleEventOut(BaseModel):
    id: int
    event_type: str
    identity_id: int
    identity_name: str | None
    username: str | None
    source_id: int | None
    source_name: str | None
    account_id: int | None
    entitlement_id: int | None
    privileged: bool
    details: dict[str, Any]
    occurred_at: datetime | None


class LifecycleEventList(BaseModel):
    items: list[LifecycleEventOut]
    total: int


class TimelineItem(BaseModel):
    kind: Literal["lifecycle_event", "audit"]
    id: int
    occurred_at: datetime | None
    # lifecycle_event
    event_type: str | None = None
    source_name: str | None = None
    privileged: bool | None = None
    details: dict[str, Any] | None = None
    # audit
    action: str | None = None
    actor: str | None = None
    audit_details: dict[str, Any] | None = None


class TimelineOut(BaseModel):
    items: list[TimelineItem]
    total: int
