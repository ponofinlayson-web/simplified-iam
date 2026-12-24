"""Campaign CSV report endpoint (split from the campaign router to keep it under 400 lines)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.auth import CurrentUser
from app.db import get_db
from app.models.campaign import CampaignItem
from app.models.entitlement import Entitlement
from app.services import campaign_service as service

router = APIRouter(prefix="/api/campaigns", tags=["campaigns"])


@router.get("/{campaign_id}/export")
async def export_campaign(
    campaign_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: CurrentUser,
) -> Response:
    """Stream the campaign report as CSV."""
    campaign = await service.get_campaign(db, campaign_id)
    rows = (
        (
            await db.execute(
                select(CampaignItem)
                .where(CampaignItem.campaign_id == campaign_id)
                .options(
                    selectinload(CampaignItem.identity), selectinload(CampaignItem.entitlement)
                )
            )
        )
        .scalars()
        .all()
    )
    source_names = await service.source_names(db)
    records = []
    for item in rows:
        identity = item.identity
        entitlement: Entitlement | None = item.entitlement
        records.append(
            {
                "campaign": campaign.name,
                "identity": identity.display_name if identity else str(item.identity_id),
                "source": source_names.get(entitlement.source_id, "") if entitlement else "",
                "entitlement": entitlement.name if entitlement else str(item.entitlement_id),
                "entitlement_type": entitlement.entitlement_type if entitlement else "",
                "decision": item.decision,
                "comment": item.comment,
                "decided_at": item.decided_at,
                "decided_by": item.decided_by,
            }
        )
    return Response(
        content=service.to_csv(records),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=campaign-{campaign.id}.csv"},
    )
