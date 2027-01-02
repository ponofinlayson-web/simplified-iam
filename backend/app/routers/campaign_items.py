"""Campaign item endpoints: list, decide, reassign (brief: POST /api/campaigns/{id}/items/…)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.audit import append_audit
from app.core.auth import CurrentUser
from app.db import get_db
from app.models.campaign import Campaign, CampaignItem
from app.models.campaign_stages import CampaignItemDecision
from app.models.identity import Identity
from app.routers.campaign_serializers import campaign_out, item_out
from app.schemas.campaign import (
    CampaignItemDecisionOut,
    CampaignItemList,
    CampaignOut,
    DecisionIn,
)
from app.schemas.governance import ReassignIn
from app.services import campaign_service as service
from app.services import campaign_stages as stage_engine
from app.services import independence
from app.services.campaign_errors import CampaignError
from app.services.catalog.queries import link_summaries

router = APIRouter(prefix="/api/campaigns", tags=["campaigns"])


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    return (
        forwarded.split(",")[0].strip()
        if forwarded
        else (request.client.host if request.client else "unknown")
    )


async def actor_identity_id(db: AsyncSession, user: CurrentUser) -> int | None:
    """The acting user's identity id (profile link, else a username match)."""
    if user.identity_id is not None:
        return user.identity_id
    identity = await db.scalar(select(Identity).where(Identity.username == user.username))
    return identity.id if identity else None


async def _mine_item_ids(db: AsyncSession, campaign: Campaign, user: CurrentUser) -> set[int]:
    """Item ids whose *current* stage resolves to the viewer (``?stage=mine``).

    A stage row with a pending decision and the viewer as its reviewer — or a legacy-shaped
    fallback where the campaign reviewer decides — is "mine". Admins see every pending item's
    stage (they may act at any stage).
    """
    rows = (
        (await db.execute(select(CampaignItem).where(CampaignItem.campaign_id == campaign.id)))
        .scalars()
        .all()
    )
    actor_id = await actor_identity_id(db, user)
    mine: set[int] = set()
    for item in rows:
        if item.decision != "pending":
            continue
        if user.role == "admin":
            mine.add(item.id)
            continue
        reviewer = await stage_engine.resolve_current_reviewer(db, campaign, item)
        if reviewer is not None and reviewer == actor_id:
            mine.add(item.id)
    return mine


async def _campaign_with_items(db: AsyncSession, campaign_id: int) -> Campaign:
    campaign = await db.get(
        Campaign,
        campaign_id,
        options=[selectinload(Campaign.items).selectinload(CampaignItem.identity)],
    )
    if campaign is None:
        raise CampaignError(404, "Campaign not found")
    return campaign


@router.get("/{campaign_id}/items", response_model=CampaignItemList)
async def list_campaign_items(
    campaign_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
    decision: str | None = Query(default=None),
    stage: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> CampaignItemList:
    """List a campaign's items, optionally filtered by decision.

    ``stage=mine`` (Phase P) narrows a multi-stage campaign to the items whose *current* stage
    resolves to the viewer — the per-stage review queue. For a legacy campaign (or a viewer the
    engine cannot attribute) it answers the plain list, so an old client's URL keeps working.
    """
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
    mine_ids: set[int] | None = None
    if stage == "mine":
        campaign_obj = await db.get(Campaign, campaign_id, options=[selectinload(Campaign.stages)])
        if campaign_obj is not None and stage_engine.is_multi_stage(campaign_obj):
            mine_ids = await _mine_item_ids(db, campaign_obj, user)
    if mine_ids is not None:
        query = query.where(CampaignItem.id.in_(mine_ids))
        count_query = count_query.where(CampaignItem.id.in_(mine_ids))
    total = int(await db.scalar(count_query) or 0)
    rows = (
        (await db.execute(query.order_by(CampaignItem.id).limit(limit).offset(offset)))
        .scalars()
        .all()
    )
    source_names = await service.source_names(db)
    summaries = await link_summaries(db, [row.entitlement_id for row in rows])
    # Phase P: attach per-stage decision history only when the campaign is multi-stage — a
    # legacy campaign's list payload keeps the exact old shape (empty stage_decisions).
    campaign_obj = await db.get(Campaign, campaign_id, options=[selectinload(Campaign.stages)])
    stage_decisions_by_item: dict[int, list[CampaignItemDecisionOut]] = {}
    if campaign_obj is not None and stage_engine.is_multi_stage(campaign_obj):
        all_rows: list[CampaignItemDecision] = []
        for row in rows:
            all_rows.extend(await stage_engine.stage_rows_for_item(db, row.id))
        reviewer_names_map = await service.reviewer_names(
            db, {r.reviewer_identity_id for r in all_rows if r.reviewer_identity_id}
        )
        for row in rows:
            stage_decisions_by_item[row.id] = [
                CampaignItemDecisionOut(
                    id=decision.id,
                    item_id=decision.item_id,
                    stage_position=decision.stage_position,
                    decision=decision.decision,
                    reviewer_identity_id=decision.reviewer_identity_id,
                    reviewer_name=reviewer_names_map.get(decision.reviewer_identity_id),
                    comment=decision.comment,
                    decided_at=decision.decided_at,
                    decided_by=decision.decided_by,
                )
                for decision in all_rows
                if decision.item_id == row.id
            ]
    return CampaignItemList(
        items=[
            item_out(row, source_names, summaries, stage_decisions_by_item.get(row.id))
            for row in rows
        ],
        total=total,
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

    Phase P: in a multi-stage campaign the actor must be the *current stage's* reviewer (or the
    campaign reviewer); an approve advances the stage, a revoke wins immediately. A stage whose
    reviewer cannot be resolved is skipped audited and the item falls through.
    """
    campaign = await _campaign_with_items(db, campaign_id)
    item = await service.get_item(db, campaign, item_id)
    actor_id = await actor_identity_id(db, user)
    is_admin = user.role == "admin"
    if stage_engine.is_multi_stage(campaign):
        rows = await stage_engine.stage_rows_for_item(db, item.id)
        stage_rows = {row.stage_position: row for row in rows}
        if item.current_stage not in stage_rows:
            # Ensure the current stage's row exists so the permission check sees its reviewer.
            current_row = await stage_engine.ensure_stage_decision(
                db, campaign, item, item.current_stage
            )
            stage_rows[item.current_stage] = current_row
        stage_engine.assert_stage_permission(
            campaign,
            item,
            stage_rows.get(item.current_stage),
            actor_identity_id=actor_id,
            is_admin=is_admin,
        )
    await independence.ensure_can_decide_item(
        db, campaign, item, actor_identity_id=actor_id, is_admin=is_admin
    )
    await service.decide_item(
        db,
        campaign,
        item,
        decision=payload.decision,
        comment=payload.comment,
        actor=user.username,
    )
    details: dict[str, Any] = {
        "campaign_id": campaign.id,
        "identity_id": item.identity_id,
        "entitlement_id": item.entitlement_id,
        "decision": item.decision,
        "comment": item.comment,
        "override_id": item.override_id,
    }
    if stage_engine.is_multi_stage(campaign):
        rows = await stage_engine.stage_rows_for_item(db, item.id)
        details["stages"] = [
            {
                "stage_position": row.stage_position,
                "decision": row.decision,
                "comment": row.comment,
                "decided_by": row.decided_by,
            }
            for row in rows
        ]
    await append_audit(
        db,
        actor=user.username,
        action="campaign_decision",
        entity_type="campaign_item",
        entity_id=item.id,
        details=details,
        ip_address=_client_ip(request),
    )
    await db.commit()
    await db.refresh(campaign)
    return await campaign_out(db, campaign)


@router.post("/{campaign_id}/items/reassign", response_model=dict)
async def reassign_campaign_items(
    campaign_id: int,
    payload: ReassignIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
) -> dict:
    """Reassign pending items (brief path); same semantics as ``POST /api/reviews/reassign``."""
    campaign = await db.get(Campaign, campaign_id)
    if campaign is None:
        raise HTTPException(404, "Campaign not found")
    items: list[CampaignItem] = []
    for item_id in payload.item_ids:
        item = await service.get_item(db, campaign, item_id)
        items.append(item)
    try:
        reassigned = await independence.reassign_items(
            db,
            campaign,
            items,
            target_role=payload.target_role,
            target_identity_id=payload.target_identity_id,
            reason=payload.reason,
            actor=user.username,
            actor_identity_id=await actor_identity_id(db, user),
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
