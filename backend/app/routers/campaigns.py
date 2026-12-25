"""Certification campaign endpoints: CRUD, generation, lifecycle, decisions, reports, queue."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.audit import append_audit
from app.core.auth import AdminUser, CurrentUser
from app.db import get_db
from app.models.campaign import Campaign, CampaignItem
from app.models.identity import Identity
from app.routers.campaign_serializers import campaign_out, item_out
from app.schemas.campaign import (
    CampaignCreate,
    CampaignItemList,
    CampaignList,
    CampaignOut,
    CampaignUpdate,
    DecisionIn,
    EstimateIn,
    EstimateOut,
    GenerateOut,
)
from app.services import campaign_service as service
from app.services import notifications as notifications_service
from app.services import policies as policies_service
from app.services.campaign_errors import CampaignError
from app.services.catalog.queries import link_summaries

router = APIRouter(prefix="/api/campaigns", tags=["campaigns"])

logger = logging.getLogger("simplified-iam.campaigns")


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    return (
        forwarded.split(",")[0].strip()
        if forwarded
        else (request.client.host if request.client else "unknown")
    )


async def _actor_identity(db: AsyncSession, user: CurrentUser) -> int | None:
    """The acting user's identity id (profile link, else a username match)."""
    if user.identity_id is not None:
        return user.identity_id
    identity = await db.scalar(select(Identity).where(Identity.username == user.username))
    return identity.id if identity else None


async def _load_campaign_with_items(db: AsyncSession, campaign_id: int) -> Campaign:
    campaign = await db.get(
        Campaign,
        campaign_id,
        options=[selectinload(Campaign.items).selectinload(CampaignItem.identity)],
    )
    if campaign is None:
        raise CampaignError(404, "Campaign not found")
    return campaign


async def _audit(
    db: AsyncSession,
    request: Request,
    admin: AdminUser,
    action: str,
    campaign: Campaign,
    **details: Any,
) -> None:
    await append_audit(
        db,
        actor=admin.username,
        action=f"campaign.{action}",
        entity_type="campaign",
        entity_id=campaign.id,
        details={"name": campaign.name, **details},
        ip_address=_client_ip(request),
    )


@router.get("", response_model=CampaignList)
async def list_campaigns(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: CurrentUser,
    status: str | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> CampaignList:
    """List campaigns, optionally filtered by status and name."""
    query = select(Campaign)
    count_query = select(func.count()).select_from(Campaign)
    if status:
        query = query.where(Campaign.status == status)
        count_query = count_query.where(Campaign.status == status)
    if q:
        query = query.where(Campaign.name.ilike(f"%{q}%"))
        count_query = count_query.where(Campaign.name.ilike(f"%{q}%"))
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
        out = await campaign_out(db, row, metrics.get(row.id))
        out.reviewer_name = (
            names.get(row.reviewer_identity_id) if row.reviewer_identity_id else None
        )
        items.append(out)
    return CampaignList(items=items, total=total)


@router.post("/estimate", response_model=EstimateOut)
async def estimate_campaign(
    payload: EstimateIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: AdminUser,
) -> EstimateOut:
    """Preview how many review items a scope would produce (read-only, admin)."""
    return EstimateOut(**await service.estimate_items(db, payload.scope))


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
        revoke_route=payload.revoke_route,
        route_other_identity_id=payload.route_other_identity_id,
        allow_self_review=bool(payload.allow_self_review),
        reminder_policy=payload.reminder_policy,
    )
    db.add(campaign)
    await db.flush()
    await _audit(db, request, admin, "create", campaign, scope=campaign.scope)
    await db.commit()
    await db.refresh(campaign)
    return await campaign_out(db, campaign)


@router.get("/{campaign_id}", response_model=CampaignOut)
async def get_campaign(
    campaign_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: CurrentUser,
) -> CampaignOut:
    """Return one campaign with its metrics."""
    return await campaign_out(db, await service.get_campaign(db, campaign_id))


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
    await _audit(db, request, admin, "update", campaign)
    await db.commit()
    await db.refresh(campaign)
    return await campaign_out(db, campaign)


@router.delete("/{campaign_id}", status_code=204)
async def delete_campaign(
    campaign_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> None:
    """Delete a campaign; its items go with it."""
    campaign = await service.get_campaign(db, campaign_id)
    await _audit(db, request, admin, "delete", campaign, status=campaign.status)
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
    await _audit(
        db,
        request,
        admin,
        "generate",
        campaign,
        generated=result["generated"],
        total=result["total"],
        replaced_pending=result["replaced_pending"],
    )
    await db.commit()
    return GenerateOut(campaign_id=campaign.id, **result)


async def _transition(
    db: AsyncSession,
    request: Request,
    admin: AdminUser,
    campaign_id: int,
    action: str,
    transition: Callable[[AsyncSession, Campaign], Awaitable[None]],
) -> CampaignOut:
    """Apply a lifecycle transition, audit it and return the refreshed campaign.

    Mail is best-effort: a failure while queueing a notification is logged and must neither
    undo nor fail the transition, so the status change and its audit entry always commit.
    """
    campaign = await _load_campaign_with_items(db, campaign_id)
    await transition(db, campaign)
    await _audit(db, request, admin, action, campaign)
    await _notify_lifecycle(db, action, campaign)
    await db.commit()
    return await campaign_out(db, campaign)


async def _notify_lifecycle(db: AsyncSession, action: str, campaign: Campaign) -> None:
    """Queue the lifecycle mail, isolating the caller's transaction from mail problems."""
    try:
        if action == "start":
            await notifications_service.notify_campaign_launched(db, campaign)
            # Phase H: open the policy-tracked reminder state per assignee right away.
            counter = {"sent": 0, "escalations": 0, "campaigns": 0, "tasks": 0, "overrides": 0}
            await policies_service.scan_campaign(
                db, campaign, now=policies_service.utcnow(), counter=counter
            )
        elif action in ("complete", "cancel"):
            await notifications_service.notify_campaign_closed(
                db, campaign, completed=(action == "complete")
            )
    except Exception:
        logger.exception("Could not queue the %s notification for campaign %s", action, campaign.id)


@router.post("/{campaign_id}/start", response_model=CampaignOut)
async def start_campaign(
    campaign_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> CampaignOut:
    """Activate a draft campaign that has review items."""
    return await _transition(db, request, admin, campaign_id, "start", service.start_campaign)


@router.post("/{campaign_id}/complete", response_model=CampaignOut)
async def complete_campaign(
    campaign_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> CampaignOut:
    """Close a campaign manually."""
    return await _transition(db, request, admin, campaign_id, "complete", service.complete_campaign)


@router.post("/{campaign_id}/cancel", response_model=CampaignOut)
async def cancel_campaign(
    campaign_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> CampaignOut:
    """Cancel an open campaign; the record is kept for its report."""
    return await _transition(db, request, admin, campaign_id, "cancel", service.cancel_campaign)


@router.post("/{campaign_id}/reopen", response_model=CampaignOut)
async def reopen_campaign(
    campaign_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> CampaignOut:
    """Return a cancelled campaign to draft."""
    return await _transition(db, request, admin, campaign_id, "reopen", service.reopen_as_draft)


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
    source_names = await service.source_names(db)
    summaries = await link_summaries(db, [row.entitlement_id for row in rows])
    return CampaignItemList(
        items=[item_out(row, source_names, summaries) for row in rows], total=total
    )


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

    An admin may decide any campaign; anyone else must be the item's effective assignee (the
    per-item assignee, else the campaign reviewer). Phase H: nobody may certify their own
    access without an approved override, administrators included.
    """
    campaign = await _load_campaign_with_items(db, campaign_id)
    item = await service.get_item(db, campaign, item_id)
    from app.services.independence import ensure_can_decide_item

    actor_identity_id = await _actor_identity(db, user)
    is_admin = user.role == "admin"
    if not is_admin:
        service.ensure_can_decide(campaign, is_admin=False, reviewer_identity_id=actor_identity_id)
        assignee = item.assignee_identity_id or campaign.reviewer_identity_id
        if assignee is not None and assignee != actor_identity_id:
            raise CampaignError(403, "You are not the assignee for this item")
    await ensure_can_decide_item(
        db, campaign, item, actor_identity_id=actor_identity_id, is_admin=is_admin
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
    return await campaign_out(db, campaign)
