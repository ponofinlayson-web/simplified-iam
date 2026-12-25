"""Identity settings singleton: the authoritative-source precedence order."""

from __future__ import annotations

from typing import Any

from sqlalchemy import JSON, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.mixins import TimestampMixin


class IdentitySettings(Base, TimestampMixin):
    """Singleton row (``id = 1``) holding the ordered list of authoritative sources.

    ``source_order`` lists *authoritative* source ids only, most significant first. The service
    normalises it on every write: missing authoritative sources are appended in id order and
    non-authoritative ids are dropped, so the stored order can never disagree with the sources.
    """

    __tablename__ = "identity_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    source_order: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    updated_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
