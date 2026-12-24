"""SyncRun model and stats helpers."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.mixins import utcnow

SYNC_STATUSES = ("pending", "running", "success", "failed", "cancelled")
SYNC_TRIGGERS = ("manual", "schedule", "upload")

EMPTY_STATS: dict[str, int] = {
    "accounts_seen": 0,
    "accounts_created": 0,
    "accounts_updated": 0,
    "accounts_missing": 0,
    "entitlements_created": 0,
    "entitlements_seen": 0,
    "identities_created": 0,
    "identities_updated": 0,
    "accounts_linked": 0,
    "entries_skipped": 0,
    # Connector-level counters (0 for file sources, which read a single local snapshot).
    "pages_fetched": 0,
    "records_mapped": 0,
}


class SyncRun(Base):
    """Recorded aggregation run for a source."""

    __tablename__ = "sync_runs"
    __table_args__ = (
        Index(
            "uq_sync_runs_inflight",
            "source_id",
            unique=True,
            sqlite_where=text("status IN ('pending','running')"),
            postgresql_where=text("status IN ('pending','running')"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int] = mapped_column(
        ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    trigger: Mapped[str] = mapped_column(String(16), default="manual", nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    stats: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    logs: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
