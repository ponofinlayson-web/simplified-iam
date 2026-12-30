"""Time-bound access endpoints (Phase N): the on-demand sweep trigger.

``POST /api/time-bound/run`` runs :func:`sweep_time_bound` once in a request, so an operator
does not have to wait for the scheduler tick to see a scheduled grant fire or an expiry revoke.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import AdminUser
from app.db import get_db
from app.services.time_bound import sweep_time_bound

router = APIRouter(prefix="/api/time-bound", tags=["time-bound"])


@router.post("/run", response_model=dict[str, Any])
async def run_time_bound(
    db: Annotated[AsyncSession, Depends(get_db)],
    _admin: AdminUser,
) -> dict[str, Any]:
    """Run the time-bound sweep once, on demand (auto-grant at start, auto-revoke at expiry)."""
    counts = await sweep_time_bound(db)
    await db.commit()
    return counts
