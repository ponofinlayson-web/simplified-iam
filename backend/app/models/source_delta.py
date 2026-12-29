"""Per-source delta aggregation state (Phase O2).

One row per directory source that has aggregated at least once. The state is deliberately
kept out of ``DataSource.connector_config``: that document is admin-owned and edit-compared
for change detection, whereas this state is connector-written on every successful run and
reset on config changes that alter what the directory returns.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.mixins import TimestampMixin

# The delta mechanism a source last used (shown on the source detail delta card).
MECHANISM_GRAPH_DELTA = "graph_delta"
MECHANISM_DIRSYNC = "dirsync"
MECHANISM_MODIFY_TIMESTAMP = "modify_timestamp"
MECHANISM_MODIFY_TIMESTAMP_USN = "modify_timestamp_usn"


class SourceDeltaState(Base, TimestampMixin):
    """A source's stored delta link / watermark / cookie.

    - Entra stores the ``@odata.deltaLink`` for ``/users/delta`` and ``/groups/delta``.
    - LDAP stores a high-water ``watermark`` (highest ``modifyTimestamp`` / ``uSNChanged``
      seen) and, for Active Directory DirSync, an opaque ``cookie``.
    """

    __tablename__ = "source_delta_states"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int] = mapped_column(
        ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False, unique=True, index=True
    )
    users_delta_link: Mapped[str | None] = mapped_column(Text, nullable=True)
    groups_delta_link: Mapped[str | None] = mapped_column(Text, nullable=True)
    watermark: Mapped[str | None] = mapped_column(Text, nullable=True)
    cookie: Mapped[str | None] = mapped_column(Text, nullable=True)
    mechanism: Mapped[str | None] = mapped_column(String(32), nullable=True)
    seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
