"""Delta aggregation state helpers (Phase O2).

The stored state is connector-owned: a sync writes it on success, a config edit or an
explicit reset clears it. The token/cookie values are opaque and never echoed back to the
API as-is; the source detail card reads only the mechanism, the watermark and the age.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.mixins import utcnow
from app.models.source_delta import SourceDeltaState


async def get_delta_state(db: AsyncSession, source_id: int) -> SourceDeltaState | None:
    """Return the stored delta state for a source, or None when it has never synced."""
    return await db.scalar(
        select(SourceDeltaState).where(SourceDeltaState.source_id == source_id)
    )


async def write_delta_state(
    db: AsyncSession,
    source_id: int,
    *,
    users_delta_link: str | None = None,
    groups_delta_link: str | None = None,
    watermark: str | None = None,
    cookie: str | None = None,
    mechanism: str | None = None,
) -> SourceDeltaState:
    """Create or update the stored delta state (all fields are replaced)."""
    state = await get_delta_state(db, source_id)
    if state is None:
        state = SourceDeltaState(source_id=source_id)
        db.add(state)
    state.users_delta_link = users_delta_link
    state.groups_delta_link = groups_delta_link
    state.watermark = watermark
    state.cookie = cookie
    state.mechanism = mechanism
    state.seen_at = utcnow()
    await db.flush()
    return state


async def clear_delta_state(db: AsyncSession, source_id: int) -> None:
    """Drop the stored delta state (the next run is a full snapshot)."""
    await db.execute(delete(SourceDeltaState).where(SourceDeltaState.source_id == source_id))


def state_summary(state: SourceDeltaState | None, *, delta_enabled: bool) -> dict[str, Any]:
    """Serialize a delta state for the source detail card (no raw tokens/cookies)."""
    if state is None:
        return {
            "delta_enabled": delta_enabled,
            "has_state": False,
            "mechanism": None,
            "seen_at": None,
            "watermark": None,
            "has_delta_link": False,
            "has_cookie": False,
        }
    seen_at: datetime | None = state.seen_at
    return {
        "delta_enabled": delta_enabled,
        "has_state": True,
        "mechanism": state.mechanism,
        "seen_at": seen_at.isoformat() if seen_at else None,
        # The LDAP high-water mark is a plain timestamp/sequence, safe and useful to show.
        "watermark": state.watermark,
        "has_delta_link": bool(state.users_delta_link or state.groups_delta_link),
        "has_cookie": bool(state.cookie),
    }
