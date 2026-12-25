"""Reviewer queue endpoints: what the current user has to decide, and badge counts."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import CurrentUser
from app.db import get_db
from app.routers.campaign_serializers import item_out
from app.schemas.campaign import ReviewQueue, ReviewQueueCounts, ReviewQueueItem
from app.services import campaign_service as service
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
