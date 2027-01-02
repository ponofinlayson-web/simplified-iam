"""Phase P "who has this access?" — one answer per entitlement, profile or business role.

The brief's front-door route is ``GET /api/who-has`` with exactly one of ``entitlement_id``,
``access_profile_id`` or ``business_role_id``; sending none or more than one is a 422. The
per-object routes on entitlements keep working (they predate the brief and the UI links to
them).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import ReadUser
from app.db import get_db
from app.schemas.domain import WhoHasEntry
from app.services import who_has as who_has_service

router = APIRouter(prefix="/api/who-has", tags=["who-has"])


def _entry(row: who_has_service.AccessHolder) -> WhoHasEntry:
    return WhoHasEntry(
        identity_id=row.identity_id,
        username=row.username,
        display_name=row.display_name,
        email=row.email,
        lifecycle_state=row.lifecycle_state,
        via=row.via,
        account_id=row.account_id,
        account_name=row.account_name,
        profile_id=row.profile_id,
        profile_name=row.profile_name,
        request_id=row.request_id,
        granted_at=row.granted_at,
    )


@router.get("", response_model=list[WhoHasEntry])
async def who_has(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
    entitlement_id: int | None = Query(default=None),
    access_profile_id: int | None = Query(default=None),
    business_role_id: int | None = Query(default=None),
) -> list[WhoHasEntry]:
    """Every holder of the addressed object and how they hold it.

    Exactly one of ``entitlement_id`` / ``access_profile_id`` / ``business_role_id`` must be
    sent; anything else is a 422. Unknown ids answer ``[]`` (the object may have been deleted
    between the listing and the question).
    """
    given = [
        value
        for value in (entitlement_id, access_profile_id, business_role_id)
        if value is not None
    ]
    if len(given) != 1:
        raise HTTPException(
            status_code=422,
            detail="Send exactly one of entitlement_id, access_profile_id or business_role_id",
        )
    if entitlement_id is not None:
        rows = await who_has_service.who_has_entitlement(db, entitlement_id)
    elif access_profile_id is not None:
        rows = await who_has_service.who_has_access_profile(db, access_profile_id)
    else:
        rows = await who_has_service.who_has_business_role(db, business_role_id)
    return [_entry(row) for row in rows]
