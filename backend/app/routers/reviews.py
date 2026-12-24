"""Reviewer queue endpoints: what the current user has to decide, and badge counts."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import CurrentUser
from app.db import get_db
from app.models.campaign import CampaignItem
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.schemas.campaign import ReviewQueue, ReviewQueueCounts, ReviewQueueItem
from app.services import campaign_service as service

router = APIRouter(prefix="/api/reviews", tags=["reviews"])


def item_out(item: CampaignItem, source_names: dict[int, str] | None = None) -> dict[str, Any]:
    """Serialize a review item with its identity, entitlement and source context."""
    identity: Identity | None = item.identity
    entitlement: Entitlement | None = item.entitlement
    return {
        "id": item.id,
        "campaign_id": item.campaign_id,
        "identity_id": item.identity_id,
        "identity_name": (identity.display_name if identity else None)
        or (identity.username if identity else None),
        "identity_username": identity.username if identity else None,
        "identity_email": identity.email if identity else None,
        "entitlement_id": item.entitlement_id,
        "entitlement_name": entitlement.name if entitlement else None,
        "entitlement_type": entitlement.entitlement_type if entitlement else None,
        "is_privileged": bool(entitlement.is_privileged) if entitlement else False,
        "source_id": entitlement.source_id if entitlement else None,
        "source_name": source_names.get(entitlement.source_id)
        if entitlement and source_names
        else None,
        "decision": item.decision,
        "comment": item.comment,
        "decided_at": item.decided_at,
        "decided_by": item.decided_by,
        "created_at": item.created_at,
    }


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
    items = [
        ReviewQueueItem(
            campaign_id=row["campaign_id"],
            campaign_name=row["campaign_name"],
            campaign_status=row["campaign_status"],
            campaign_due_at=row["campaign_due_at"],
            item=item_out(row["item"], row["source_names"]),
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
