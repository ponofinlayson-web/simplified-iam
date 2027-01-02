"""Response serializers for campaign endpoints (kept out of the router for size)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.campaign import Campaign, CampaignItem
from app.models.campaign_stages import CampaignItemDecision
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.schemas.campaign import (
    CampaignItemDecisionOut,
    CampaignMetrics,
    CampaignOut,
    CampaignSignoffOut,
    CampaignStageOut,
    StageProgressOut,
)
from app.schemas.catalog import CatalogLinkSummary
from app.services import campaign_service as service
from app.services import campaign_stages as stage_engine


async def _stage_progress(db: AsyncSession, campaign: Campaign) -> list[StageProgressOut]:
    """Decision counts per stage across the campaign's items (0 rows for legacy campaigns)."""
    if "stages" not in campaign.__dict__:
        # After a commit the collection is expired; a lazy-load would raise MissingGreenlet.
        await db.refresh(campaign, attribute_names=["stages"])
    if not campaign.stages:
        return []
    rows = (
        await db.execute(
            select(
                CampaignItemDecision.stage_position,
                CampaignItemDecision.decision,
                func.count(CampaignItemDecision.id),
            )
            .join(CampaignItem, CampaignItem.id == CampaignItemDecision.item_id)
            .where(CampaignItem.campaign_id == campaign.id)
            .group_by(CampaignItemDecision.stage_position, CampaignItemDecision.decision)
        )
    ).all()
    counts: dict[int, dict[str, int]] = {}
    for position, decision, count in rows:
        counts.setdefault(int(position), {})[str(decision)] = int(count)
    progress: list[StageProgressOut] = []
    for stage in campaign.stages:
        stage_counts = counts.get(stage.position, {})
        progress.append(
            StageProgressOut(
                position=stage.position,
                kind=stage.kind,
                label=stage_engine.stage_label(stage.kind),
                pending=stage_counts.get("pending", 0),
                approved=stage_counts.get("approved", 0),
                revoked=stage_counts.get("revoked", 0),
                skipped=stage_counts.get("skipped", 0),
            )
        )
    return progress


async def _signoff_names(db: AsyncSession, campaign: Campaign) -> dict[int, str]:
    # After a commit the collection is expired; a lazy-load would raise MissingGreenlet in
    # async, so refresh it explicitly (an awaited query is safe here).
    if "signoffs" not in campaign.__dict__:
        await db.refresh(campaign, attribute_names=["signoffs"])
    ids = {s.signer_identity_id for s in campaign.signoffs if s.signer_identity_id}
    return await service.reviewer_names(db, ids)


async def campaign_out(
    db: AsyncSession,
    campaign: Campaign,
    metrics: CampaignMetrics | None = None,
    reviewer_names: dict[int, str] | None = None,
) -> CampaignOut:
    if reviewer_names is None:
        reviewer_names = await service.reviewer_names(
            db, {campaign.reviewer_identity_id} if campaign.reviewer_identity_id else set()
        )
    signoff_names = await _signoff_names(db, campaign)
    return CampaignOut(
        id=campaign.id,
        name=campaign.name,
        description=campaign.description,
        status=campaign.status,
        scope=dict(campaign.scope or {}),
        reviewer_identity_id=campaign.reviewer_identity_id,
        reviewer_name=reviewer_names.get(campaign.reviewer_identity_id)
        if campaign.reviewer_identity_id
        else None,
        due_at=campaign.due_at,
        created_by=campaign.created_by,
        created_at=campaign.created_at,
        updated_at=campaign.updated_at,
        completed_at=campaign.completed_at,
        metrics=metrics if metrics is not None else await service.metrics_for(db, campaign),
        revoke_route=campaign.revoke_route,
        route_other_identity_id=campaign.route_other_identity_id,
        allow_self_review=bool(campaign.allow_self_review),
        reminder_policy=campaign.reminder_policy,
        stages=[
            CampaignStageOut(
                position=stage.position,
                kind=stage.kind,
                label=stage_engine.stage_label(stage.kind),
            )
            for stage in campaign.stages
        ],
        stage_progress=await _stage_progress(db, campaign),
        signoffs=[
            CampaignSignoffOut(
                id=signoff.id,
                campaign_id=signoff.campaign_id,
                signer_identity_id=signoff.signer_identity_id,
                signer_name=signoff_names.get(signoff.signer_identity_id)
                if signoff.signer_identity_id
                else None,
                statement=signoff.statement,
                signed_at=signoff.signed_at,
                summary_sha256=signoff.summary_sha256,
                created_by=signoff.created_by,
            )
            for signoff in campaign.signoffs
        ],
    )


def item_out(
    item: CampaignItem,
    source_names: dict[int, str] | None = None,
    catalog: dict[int, CatalogLinkSummary] | None = None,
    stage_decisions: list[CampaignItemDecisionOut] | None = None,
) -> dict[str, Any]:
    """Serialize a review item; ``catalog`` maps entitlement id → linked catalog role summary.

    ``stage_decisions`` carries the item's per-stage rows when the campaign is multi-stage;
    legacy campaigns omit the argument and the payload defaults (``current_stage=1``,
    empty history) keep the old shape exactly.
    """
    identity: Identity | None = item.identity
    entitlement: Entitlement | None = item.entitlement
    summary = catalog.get(item.entitlement_id) if catalog else None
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
        "privileged_source": "catalog" if summary and summary.privileged else "entitlement",
        "catalog": summary.model_dump() if summary else None,
        "source_id": entitlement.source_id if entitlement else None,
        "source_name": source_names.get(entitlement.source_id)
        if entitlement and source_names
        else None,
        "decision": item.decision,
        "comment": item.comment,
        "assignee_identity_id": item.assignee_identity_id,
        "assignee_name": (item.assignee.display_name or item.assignee.username)
        if item.assignee
        else None,
        "self_review_locked": bool(item.self_review_locked),
        "reassigned_from_identity_id": item.reassigned_from_identity_id,
        "reassigned_by": item.reassigned_by,
        "reassigned_at": item.reassigned_at,
        "reassignment_reason": item.reassignment_reason,
        "override_id": item.override_id,
        "decided_at": item.decided_at,
        "decided_by": item.decided_by,
        "created_at": item.created_at,
        "current_stage": item.current_stage,
        "stage_decisions": stage_decisions or [],
    }
