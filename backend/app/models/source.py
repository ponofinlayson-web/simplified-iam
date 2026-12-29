"""DataSource and SourceFile models."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.secrets import EncryptedText
from app.db import Base
from app.models.mixins import TimestampMixin, utcnow

SOURCE_TYPES = (
    "delimited_file",
    "ldap",
    "entra",
    "web_api",
    "scim",
    "google_workspace",
)


class DataSource(Base, TimestampMixin):
    """A connected system of record (file, LDAP, Entra, REST API)."""

    __tablename__ = "data_sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False, default="delimited_file")
    owner_identity_id: Mapped[int | None] = mapped_column(
        ForeignKey("identities.id", ondelete="SET NULL"), nullable=True
    )
    # Phase H: the technical contact responsible for access changes on this source.
    technician_identity_id: Mapped[int | None] = mapped_column(
        ForeignKey("identities.id", ondelete="SET NULL"), nullable=True
    )
    is_authoritative: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    connector_config: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    connector_secret: Mapped[str | None] = mapped_column(
        EncryptedText("data_sources:connector_secret"), nullable=True
    )
    account_schema: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    correlation_config: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, default=list, nullable=False
    )
    sync_interval_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    next_sync_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    delete_guard_percent: Mapped[int] = mapped_column(Integer, default=10, nullable=False)

    owner: Mapped[Identity | None] = relationship(  # noqa: F821
        foreign_keys=[owner_identity_id], viewonly=True, lazy="selectin"
    )
    technician: Mapped[Identity | None] = relationship(  # noqa: F821
        foreign_keys=[technician_identity_id], viewonly=True, lazy="selectin"
    )
    files: Mapped[list[SourceFile]] = relationship(
        back_populates="source",
        cascade="all, delete-orphan",
        order_by="SourceFile.id.desc()",
        lazy="selectin",
    )

    @property
    def has_secret(self) -> bool:
        """True when a connector secret is stored (value is never exposed)."""
        return bool(self.connector_secret)


class SourceFile(Base):
    """Stored upload for a delimited-file source; each upload replaces the snapshot."""

    __tablename__ = "source_files"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int] = mapped_column(
        ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False, index=True
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str | None] = mapped_column(String(120), nullable=True)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    content: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    source: Mapped[DataSource] = relationship(back_populates="files")
