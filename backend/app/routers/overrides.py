"""Self-approval override endpoints: request, decide, list — plus review-item reassignment."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import AdminUser, CurrentUser
from app.db import get_db
from app.models.campaign import Campaign, CampaignItem
from app.models.identity import Identity
from app.models.routing import SelfApprovalOverride
from app.schemas.governance import (
    OverrideDecideIn,
    OverrideList,
    OverrideOut,
    OverrideRequestIn,
    ReassignIn,
)
from app.services import independence
from app.services.campaign_errors import CampaignError

router = APIRouter(prefix="/api/overrides", tags=["overrides"])


def _client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else None


async def _actor_identity(db: AsyncSession, user: CurrentUser) -> int | None:
    if user.identity_id is not None:
        return user.identity_id
    identity = await db.scalar(select(Identity).where(Identity.username == user.username))
    return identity.id if identity else None


@router.get("", response_model=OverrideList)
async def list_overrides(
    db: Annotated[AsyncSession, Depends(get_db)],
    _user: CurrentUser,
    status: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> Any:
    rows, total = await independence.list_overrides(db, status=status, limit=limit, offset=offset)
    return OverrideList(
        items=[await independence.override_out(db, row) for row in rows], total=total
    )


@router.post("", response_model=OverrideOut)
async def request_override(
    payload: OverrideRequestIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
) -> Any:
    try:
        override = await independence.request_override(
            db,
            reference_type=payload.reference_type,
            reference_id=payload.reference_id,
            requested_for_identity_id=payload.requested_for_identity_id,
            reason=payload.reason,
            actor=user.username,
            actor_identity_id=await _actor_identity(db, user),
            is_admin=user.role == "admin",
            ip_address=_client_ip(request),
        )
    except CampaignError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    await db.commit()
    return await independence.override_out(db, override)


@router.post("/{override_id}/decide", response_model=OverrideOut)
async def decide_override(
    override_id: int,
    payload: OverrideDecideIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> Any:
    override = await db.get(SelfApprovalOverride, override_id)
    if override is None:
        raise HTTPException(404, "Override not found")
    try:
        override = await independence.decide_override(
            db,
            override,
            approve=payload.approve,
            note=payload.note,
            actor=admin.username,
            actor_identity_id=await _actor_identity(db, admin),
            is_admin=True,
            ip_address=_client_ip(request),
        )
    except CampaignError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    await db.commit()
    return await independence.override_out(db, override)


@router.post("/reviews/reassign", response_model=dict)
async def reassign_reviews(
    payload: ReassignIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
) -> Any:
    items = []
    for item_id in payload.item_ids:
        item = await db.get(CampaignItem, item_id)
        if item is None:
            raise HTTPException(404, f"Review item {item_id} not found")
        items.append(item)
    campaign_id = items[0].campaign_id
    if any(item.campaign_id != campaign_id for item in items):
        raise HTTPException(422, "All items must belong to the same campaign")
    campaign = await db.get(Campaign, campaign_id)
    if campaign is None:
        raise HTTPException(404, "Campaign not found")
    try:
        reassigned = await independence.reassign_items(
            db,
            campaign,
            items,
            target_role=payload.target_role,
            target_identity_id=payload.target_identity_id,
            reason=payload.reason,
            actor=user.username,
            actor_identity_id=await _actor_identity(db, user),
            is_admin=user.role == "admin",
            ip_address=_client_ip(request),
        )
    except CampaignError as exc:
        # The independence errors carry their own status; keep the {detail} contract.
        raise HTTPException(exc.status_code, exc.detail) from exc
    await db.commit()
    return {
        "reassigned": [
            {
                "id": item.id,
                "assignee_identity_id": item.assignee_identity_id,
                "reassigned_from_identity_id": item.reassigned_from_identity_id,
            }
            for item in reassigned
        ]
    }
