"""Certification campaign endpoints: CRUD, generation, lifecycle, decisions, reports, queue."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.audit import append_audit
from app.core.auth import AdminUser, CurrentUser
from app.db import get_db
from app.models.campaign import Campaign, CampaignItem
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.schemas.campaign import (
    CampaignCreate,
    CampaignItemList,
    CampaignList,
    CampaignMetrics,
    CampaignOut,
    CampaignUpdate,
    DecisionIn,
    GenerateOut,
    ReviewQueue,
    ReviewQueueCounts,
    ReviewQueueItem,
)
from app.services import campaign_service as service
from app.services.campaign_errors import CampaignError

router = APIRouter(prefix="/api/campaigns", tags=["campaigns"])
reviews = APIRouter(prefix="/api/reviews", tags=["reviews"])


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    return (
        forwarded.split(",")[0].strip()
        if forwarded
        else (request.client.host if request.client else "unknown")
    )


async def _campaign_out(
    db: AsyncSession, campaign: Campaign, metrics: CampaignMetrics | None = None
) -> CampaignOut:
    names = await service.reviewer_names(
        db, {campaign.reviewer_identity_id} if campaign.reviewer_identity_id else set()
    )
    return CampaignOut(
        id=campaign.id,
        name=campaign.name,
        description=campaign.description,
        status=campaign.status,
        scope=dict(campaign.scope or {}),
        reviewer_identity_id=campaign.reviewer_identity_id,
        reviewer_name=names.get(campaign.reviewer_identity_id)
        if campaign.reviewer_identity_id
        else None,
        due_at=campaign.due_at,
        created_by=campaign.created_by,
        created_at=campaign.created_at,
        updated_at=campaign.updated_at,
        completed_at=campaign.completed_at,
        metrics=metrics if metrics is not None else await service.metrics_for(db, campaign),
    )


def _item_out(item: CampaignItem, source_names: dict[int, str] | None = None) -> dict[str, Any]:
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


async def _load_campaign_with_items(db: AsyncSession, campaign_id: int) -> Campaign:
    campaign = await db.get(
        Campaign,
        campaign_id,
        options=[selectinload(Campaign.items).selectinload(CampaignItem.identity)],
    )
    if campaign is None:
        raise CampaignError(404, "Campaign not found")
    return campaign


@router.get("", response_model=CampaignList)
async def list_campaigns(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: CurrentUser,
    status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> CampaignList:
    """List campaigns, optionally filtered by status."""
    query = select(Campaign)
    count_query = select(func.count()).select_from(Campaign)
    if status:
        query = query.where(Campaign.status == status)
        count_query = count_query.where(Campaign.status == status)
    total = int(await db.scalar(count_query) or 0)

    rows = (
        (await db.execute(query.order_by(Campaign.id.desc()).limit(limit).offset(offset)))
        .scalars()
        .all()
    )
    reviewer_ids = {row.reviewer_identity_id for row in rows if row.reviewer_identity_id}
    names = await service.reviewer_names(db, reviewer_ids)
    metrics = await service.metrics_for_many(db, [row.id for row in rows])
    items = []
    for row in rows:
        out = await _campaign_out(db, row, metrics.get(row.id))
        out.reviewer_name = (
            names.get(row.reviewer_identity_id) if row.reviewer_identity_id else None
        )
        items.append(out)
    return CampaignList(items=items, total=total)


@router.post("", response_model=CampaignOut, status_code=201)
async def create_campaign(
    payload: CampaignCreate,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> CampaignOut:
    """Create a draft campaign."""
    reviewer = await db.get(Identity, payload.reviewer_identity_id)
    if reviewer is None:
        raise HTTPException(status_code=422, detail="Reviewer identity does not exist")
    campaign = Campaign(
        name=payload.name,
        description=payload.description,
        status="draft",
        scope=payload.scope.model_dump(),
        reviewer_identity_id=payload.reviewer_identity_id,
        due_at=payload.due_at,
        created_by=admin.username,
    )
    db.add(campaign)
    await db.flush()
    await append_audit(
        db,
        actor=admin.username,
        action="campaign.create",
        entity_type="campaign",
        entity_id=campaign.id,
        details={"name": campaign.name, "scope": campaign.scope},
        ip_address=_client_ip(request),
    )
    await db.commit()
    await db.refresh(campaign)
    return await _campaign_out(db, campaign)


@router.get("/{campaign_id}", response_model=CampaignOut)
async def get_campaign(
    campaign_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: CurrentUser,
) -> CampaignOut:
    """Return one campaign with its metrics."""
    return await _campaign_out(db, await service.get_campaign(db, campaign_id))


@router.put("/{campaign_id}", response_model=CampaignOut)
async def update_campaign(
    campaign_id: int,
    payload: CampaignUpdate,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> CampaignOut:
    """Edit a draft campaign."""
    campaign = await service.get_campaign(db, campaign_id)
    if (
        payload.reviewer_identity_id is not None
        and await db.get(Identity, payload.reviewer_identity_id) is None
    ):
        raise HTTPException(status_code=422, detail="Reviewer identity does not exist")
    await service.update_draft(db, campaign, payload)
    await append_audit(
        db,
        actor=admin.username,
        action="campaign.update",
        entity_type="campaign",
        entity_id=campaign.id,
        details={"name": campaign.name},
        ip_address=_client_ip(request),
    )
    await db.commit()
    await db.refresh(campaign)
    return await _campaign_out(db, campaign)


@router.delete("/{campaign_id}", status_code=204)
async def delete_campaign(
    campaign_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> None:
    """Delete a campaign; its items go with it."""
    campaign = await service.get_campaign(db, campaign_id)
    await append_audit(
        db,
        actor=admin.username,
        action="campaign.delete",
        entity_type="campaign",
        entity_id=campaign.id,
        details={"name": campaign.name, "status": campaign.status},
        ip_address=_client_ip(request),
    )
    await db.delete(campaign)
    await db.commit()


@router.post("/{campaign_id}/generate", response_model=GenerateOut)
async def generate_campaign_items(
    campaign_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> GenerateOut:
    """Create one review item per (identity, entitlement) pair currently held in scope.

    Idempotent: existing items and their decisions are kept, and only *pending* items are
    replaced, so regenerating never loses a reviewer's work.
    """
    campaign = await service.get_campaign(db, campaign_id)
    if campaign.status not in ("draft", "active"):
        raise CampaignError(409, f"Cannot generate items for a {campaign.status} campaign")
    result = await service.generate_items(db, campaign)
    await append_audit(
        db,
        actor=admin.username,
        action="campaign.generate",
        entity_type="campaign",
        entity_id=campaign.id,
        details={
            "generated": result["generated"],
            "total": result["total"],
            "replaced_pending": result["replaced_pending"],
        },
        ip_address=_client_ip(request),
    )
    await db.commit()
    return GenerateOut(campaign_id=campaign.id, **result)


@router.post("/{campaign_id}/start", response_model=CampaignOut)
async def start_campaign(
    campaign_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> CampaignOut:
    """Activate a draft campaign that has review items."""
    campaign = await _load_campaign_with_items(db, campaign_id)
    await service.start_campaign(db, campaign)
    await append_audit(
        db,
        actor=admin.username,
        action="campaign.start",
        entity_type="campaign",
        entity_id=campaign.id,
        details={"name": campaign.name},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return await _campaign_out(db, campaign)


@router.post("/{campaign_id}/complete", response_model=CampaignOut)
async def complete_campaign(
    campaign_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> CampaignOut:
    """Close a campaign manually."""
    campaign = await _load_campaign_with_items(db, campaign_id)
    await service.complete_campaign(db, campaign)
    await append_audit(
        db,
        actor=admin.username,
        action="campaign.complete",
        entity_type="campaign",
        entity_id=campaign.id,
        details={"name": campaign.name},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return await _campaign_out(db, campaign)


@router.post("/{campaign_id}/cancel", response_model=CampaignOut)
async def cancel_campaign(
    campaign_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> CampaignOut:
    """Cancel an open campaign; the record is kept for its report."""
    campaign = await _load_campaign_with_items(db, campaign_id)
    await service.cancel_campaign(db, campaign)
    await append_audit(
        db,
        actor=admin.username,
        action="campaign.cancel",
        entity_type="campaign",
        entity_id=campaign.id,
        details={"name": campaign.name},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return await _campaign_out(db, campaign)


@router.post("/{campaign_id}/reopen", response_model=CampaignOut)
async def reopen_campaign(
    campaign_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> CampaignOut:
    """Return a cancelled campaign to draft."""
    campaign = await _load_campaign_with_items(db, campaign_id)
    await service.reopen_as_draft(db, campaign)
    await append_audit(
        db,
        actor=admin.username,
        action="campaign.reopen",
        entity_type="campaign",
        entity_id=campaign.id,
        details={"name": campaign.name},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return await _campaign_out(db, campaign)


@router.get("/{campaign_id}/items", response_model=CampaignItemList)
async def list_campaign_items(
    campaign_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: CurrentUser,
    decision: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> CampaignItemList:
    """List a campaign's items, optionally filtered by decision."""
    await service.get_campaign(db, campaign_id)
    query = (
        select(CampaignItem)
        .where(CampaignItem.campaign_id == campaign_id)
        .options(selectinload(CampaignItem.identity), selectinload(CampaignItem.entitlement))
    )
    if decision:
        query = query.where(CampaignItem.decision == decision)
    count_query = (
        select(func.count())
        .select_from(CampaignItem)
        .where(CampaignItem.campaign_id == campaign_id)
    )
    if decision:
        count_query = count_query.where(CampaignItem.decision == decision)
    total = int(await db.scalar(count_query) or 0)
    rows = (
        (await db.execute(query.order_by(CampaignItem.id).limit(limit).offset(offset)))
        .scalars()
        .all()
    )
    source_names = await service._source_names(db)
    return CampaignItemList(items=[_item_out(row, source_names) for row in rows], total=total)


@router.post("/{campaign_id}/items/{item_id}/decide", response_model=CampaignOut)
async def decide_campaign_item(
    campaign_id: int,
    item_id: int,
    payload: DecisionIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
) -> CampaignOut:
    """Approve or revoke one item; revocation requires a comment.

    An admin may decide any campaign; anyone else must be its assigned reviewer.
    """
    campaign = await _load_campaign_with_items(db, campaign_id)
    item = await service.get_item(db, campaign, item_id)
    service.ensure_can_decide(
        campaign, is_admin=user.role == "admin", reviewer_identity_id=user.identity_id
    )
    await service.decide_item(
        db,
        campaign,
        item,
        decision=payload.decision,
        comment=payload.comment,
        actor=user.username,
    )
    await append_audit(
        db,
        actor=user.username,
        action="campaign_decision",
        entity_type="campaign_item",
        entity_id=item.id,
        details={
            "campaign_id": campaign.id,
            "identity_id": item.identity_id,
            "entitlement_id": item.entitlement_id,
            "decision": item.decision,
            "comment": item.comment,
        },
        ip_address=_client_ip(request),
    )
    await db.commit()
    await db.refresh(campaign)
    return await _campaign_out(db, campaign)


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
                .where(CampaignItem.campaign_id == campaign.id)
                .options(
                    selectinload(CampaignItem.identity), selectinload(CampaignItem.entitlement)
                )
                .order_by(CampaignItem.id)
            )
        )
        .scalars()
        .all()
    )
    source_names = await service._source_names(db)
    records = []
    for item in rows:
        identity = item.identity
        entitlement = item.entitlement
        records.append(
            {
                "campaign": campaign.name,
                "identity": identity.username if identity else str(item.identity_id),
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


@reviews.get("/queue", response_model=ReviewQueue)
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
            item=_item_out(row["item"], row["source_names"]),
        )
        for row in result["items"]
    ]
    return ReviewQueue(items=items, total=result["total"], campaigns=result["campaigns"])


@reviews.get("/counts", response_model=ReviewQueueCounts)
async def review_counts(
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
) -> ReviewQueueCounts:
    """Badge counts for the current user's review queue."""
    counts = await service.queue_counts(
        db, reviewer_identity_id=user.identity_id, is_admin=user.role == "admin"
    )
    return ReviewQueueCounts(**counts)
