"""Reviewer queue endpoints: what the current user has to decide, and badge counts."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import CurrentUser
from app.db import get_db
from app.models.campaign import Campaign, CampaignItem
from app.routers.campaign_serializers import item_out
from app.schemas.campaign import ReviewQueue, ReviewQueueCounts, ReviewQueueItem
from app.schemas.governance import ReassignIn
from app.services import campaign_service as service
from app.services import independence
from app.services.campaign_errors import CampaignError
from app.services.catalog.queries import link_summaries

router = APIRouter(prefix="/api/reviews", tags=["reviews"])


@router.get("/queue", response_model=ReviewQueue)
async def review_queue(
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
    campaign_id: int | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> ReviewQueue:
    """Pending items the current user may decide, across active campaigns."""
    result = await service.reviewer_queue(
        db,
        reviewer_identity_id=user.identity_id,
        is_admin=user.role == "admin",
        campaign_id=campaign_id,
        limit=limit,
        offset=offset,
    )
    summaries = await link_summaries(db, [row["item"].entitlement_id for row in result["items"]])
    items = [
        ReviewQueueItem(
            campaign_id=row["campaign_id"],
            campaign_name=row["campaign_name"],
            campaign_status=row["campaign_status"],
            campaign_due_at=row["campaign_due_at"],
            item=item_out(row["item"], row["source_names"], summaries),
        )
        for row in result["items"]
    ]
    return ReviewQueue(items=items, total=result["total"], campaigns=result["campaigns"])


@router.get("/counts", response_model=ReviewQueueCounts)
async def review_counts(
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
) -> ReviewQueueCounts:
    """Badge counts for the current user's review queue."""
    counts = await service.queue_counts(
        db, reviewer_identity_id=user.identity_id, is_admin=user.role == "admin"
    )
    return ReviewQueueCounts(**counts)


@router.post("/reassign", response_model=dict)
async def reassign_reviews(
    payload: ReassignIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
) -> dict:
    """Reassign pending items to the manager / source owner / technician / another identity."""
    items: list[CampaignItem] = []
    for item_id in payload.item_ids:
        item = await db.get(CampaignItem, item_id)
        if item is None:
            raise HTTPException(404, f"Review item {item_id} not found")
        items.append(item)
    if any(item.campaign_id != items[0].campaign_id for item in items):
        raise HTTPException(422, "All items must belong to the same campaign")
    campaign = await db.get(Campaign, items[0].campaign_id)
    if campaign is None:
        raise HTTPException(404, "Campaign not found")
    actor_identity_id = user.identity_id
    if actor_identity_id is None:
        from sqlalchemy import select

        from app.models.identity import Identity

        identity = await db.scalar(select(Identity).where(Identity.username == user.username))
        actor_identity_id = identity.id if identity else None
    try:
        reassigned = await independence.reassign_items(
            db,
            campaign,
            items,
            target_role=payload.target_role,
            target_identity_id=payload.target_identity_id,
            reason=payload.reason,
            actor=user.username,
            actor_identity_id=actor_identity_id,
            is_admin=user.role == "admin",
            ip_address=_client_ip(request),
        )
    except CampaignError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    await db.commit()
    return {
        "reassigned": len(reassigned),
        "items": [
            {
                "id": item.id,
                "assignee_identity_id": item.assignee_identity_id,
                "reassigned_from_identity_id": item.reassigned_from_identity_id,
            }
            for item in reassigned
        ],
    }


def _client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else None
