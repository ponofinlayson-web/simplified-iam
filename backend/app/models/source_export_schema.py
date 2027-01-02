"""Verified vendor export schemas: shipped data staged per tenant, edited by admins.

One row per Role Catalog vendor: the shipped file's verified export schema is staged here on
first access (and refreshed by the loader), and the ``columns`` copy is what administrators
edit — descriptions, which columns are entitlement columns, which of those are privileged.
The shipped copy is kept alongside the staged one so *reset to verified* always has the
original to restore, and an edited tenant copy never silently absorbs a file update.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.mixins import utcnow


class SourceExportSchema(Base):
    """A vendor's verified user-access export schema (staged copy editable by admins)."""

    __tablename__ = "source_export_schemas"

    code: Mapped[str] = mapped_column(String(64), primary_key=True)
    vendor: Mapped[str] = mapped_column(String(120), nullable=False)
    product: Mapped[str] = mapped_column(String(120), nullable=False)
    export_name: Mapped[str] = mapped_column(String(255), nullable=False)
    format: Mapped[str] = mapped_column(String(16), nullable=False, default="csv")
    delimiter: Mapped[str] = mapped_column(String(4), nullable=False, default=",")
    docs_url: Mapped[str] = mapped_column(String(1024), nullable=False, default="")
    reviewed_at: Mapped[str] = mapped_column(String(10), nullable=False)
    confidence: Mapped[str] = mapped_column(String(16), nullable=False, default="partial")
    notes: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    sources: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    # The verified columns exactly as shipped (refreshed by the loader; never admin-edited).
    shipped: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    # The staged copy administrators edit; starts as a copy of ``shipped``.
    columns: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    loaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
