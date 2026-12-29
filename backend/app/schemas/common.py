"""Shared Pydantic field types.

``NaiveUTC`` is the input boundary for every client-supplied datetime: the application stores
naive UTC timestamps (``models.mixins.utcnow``), so an offset-aware value is converted to UTC
and its ``tzinfo`` stripped before it reaches a model. SQLite tolerates offset-aware values, but
Postgres ``TIMESTAMP WITHOUT TIME ZONE`` rejects them, which is why the normalisation lives here
rather than in the database layer.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from pydantic import AfterValidator


def _naive_utc(value: datetime) -> datetime:
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


NaiveUTC = Annotated[datetime, AfterValidator(_naive_utc)]
