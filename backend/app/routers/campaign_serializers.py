"""Response serializers for campaign endpoints (kept out of the router for size)."""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.campaign import Campaign, CampaignItem
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.schemas.campaign import CampaignMetrics, CampaignOut
from app.schemas.catalog import CatalogLinkSummary
from app.services import campaign_service as service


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
    )


def item_out(
    item: CampaignItem,
    source_names: dict[int, str] | None = None,
    catalog: dict[int, CatalogLinkSummary] | None = None,
) -> dict[str, Any]:
    """Serialize a review item; ``catalog`` maps entitlement id → linked catalog role summary."""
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
    }
