"""Lifecycle events: the typed, append-only log derived from sync diffs (Phase L).

One row per (identity, event, sync run); ``dedupe_key`` makes derivation idempotent so a re-run
of the same sync never duplicates an event. The event vocabulary is the same fixed enum as the
automation rules (:data:`app.models.automation.AUTOMATION_EVENT_TYPES`) — the events are the
record, the rules act on it.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.mixins import utcnow


class LifecycleEvent(Base):
    """One derived joiner / mover / leaver / access-granted / access-removed event."""

    __tablename__ = "lifecycle_events"
    __table_args__ = (
        Index("ix_lifecycle_events_type_occurred", "event_type", "occurred_at"),
        Index("ix_lifecycle_events_identity_type", "identity_id", "event_type"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    identity_id: Mapped[int] = mapped_column(
        ForeignKey("identities.id", ondelete="CASCADE"), nullable=False, index=True
    )
    event_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    source_id: Mapped[int | None] = mapped_column(
        ForeignKey("data_sources.id", ondelete="SET NULL"), nullable=True
    )
    sync_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("sync_runs.id", ondelete="SET NULL"), nullable=True
    )
    account_id: Mapped[int | None] = mapped_column(
        ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True
    )
    entitlement_id: Mapped[int | None] = mapped_column(
        ForeignKey("entitlements.id", ondelete="SET NULL"), nullable=True
    )
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    # sha1(f"{sync_run_id}:{event_type}:{identity_id}:{account_id or 0}:{entitlement_id or 0}")[:40]
    # — unique so a replayed sync (same run id) is a no-op per (identity, event, sync run).
    dedupe_key: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
