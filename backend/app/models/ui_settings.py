"""UI settings singleton: instance-wide defaults for time zone and language."""

from __future__ import annotations

from sqlalchemy import Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.mixins import TimestampMixin

DEFAULT_TIMEZONE = "UTC"
DEFAULT_LANGUAGE = "en"


class UiSettings(Base, TimestampMixin):
    """Singleton row (``id = 1``) holding the instance UI defaults.

    ``users.timezone`` / ``users.language`` override these per user; the defaults apply when a
    user has not chosen (and to surfaces without a user). The DB keeps storing UTC regardless.
    """

    __tablename__ = "ui_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    default_timezone: Mapped[str] = mapped_column(
        String(64), default=DEFAULT_TIMEZONE, nullable=False
    )
    default_language: Mapped[str] = mapped_column(
        String(16), default=DEFAULT_LANGUAGE, nullable=False
    )
