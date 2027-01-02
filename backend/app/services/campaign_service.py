"""Campaign service: item generation, the lifecycle state machine, decisions and reports.

The router stays thin; every rule about what a campaign may do next lives here so the tests can
exercise the state machine without HTTP.
"""

from __future__ import annotations

import csv
import io
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, false, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.account import Account
from app.models.campaign import CAMPAIGN_STATUSES, Campaign, CampaignItem
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.models.mixins import utcnow
from app.models.source import DataSource
from app.schemas.campaign import CampaignMetrics, CampaignScope, CampaignUpdate
from app.services.campaign_errors import CampaignError

DUE_SOON_DAYS = 7


async def get_campaign(db: AsyncSession, campaign_id: int) -> Campaign:
    """Load a campaign or raise 404."""
    campaign = await db.get(Campaign, campaign_id)
    if campaign is None:
        raise CampaignError(404, "Campaign not found")
    return campaign


async def reviewer_names(db: AsyncSession, ids: set[int]) -> dict[int, str]:
    if not ids:
        return {}
    rows = await db.execute(
        select(Identity.id, Identity.username, Identity.display_name).where(Identity.id.in_(ids))
    )
    return {row.id: row.display_name or row.username for row in rows}


async def source_names(db: AsyncSession) -> dict[int, str]:
    rows = await db.execute(select(DataSource.id, DataSource.name))
    return {row.id: row.name for row in rows}


async def metrics_for(db: AsyncSession, campaign: Campaign) -> CampaignMetrics:
    """Count items per decision and derive completion."""
    rows = (
        await db.execute(
            select(CampaignItem.decision, CampaignItem.id).where(
                CampaignItem.campaign_id == campaign.id
            )
        )
    ).all()
    counts = {"pending": 0, "approved": 0, "revoked": 0}
    for decision, _ in rows:
        counts[decision] = counts.get(decision, 0) + 1
    total = len(rows)
    decided = total - counts["pending"]
    return CampaignMetrics(
        total=total,
        pending=counts["pending"],
        approved=counts["approved"],
        revoked=counts["revoked"],
        completion_percent=round(100 * decided / total, 1) if total else 0.0,
    )


async def metrics_for_many(db: AsyncSession, campaign_ids: list[int]) -> dict[int, CampaignMetrics]:
    """One grouped query for a page of campaigns, so listing does not become N+1."""
    if not campaign_ids:
        return {}
    rows = (
        await db.execute(
            select(CampaignItem.campaign_id, CampaignItem.decision, func.count())
            .where(CampaignItem.campaign_id.in_(campaign_ids))
            .group_by(CampaignItem.campaign_id, CampaignItem.decision)
        )
    ).all()
    counts: dict[int, dict[str, int]] = {}
    for campaign_id, decision, count in rows:
        counts.setdefault(int(campaign_id), {})[decision] = int(count)
    result: dict[int, CampaignMetrics] = {}
    for campaign_id in campaign_ids:
        per_decision = counts.get(campaign_id, {})
        total = sum(per_decision.values())
        pending = per_decision.get("pending", 0)
        result[campaign_id] = CampaignMetrics(
            total=total,
            pending=pending,
            approved=per_decision.get("approved", 0),
            revoked=per_decision.get("revoked", 0),
            completion_percent=round(100 * (total - pending) / total, 1) if total else 0.0,
        )
    return result


def _in_scope(entitlement: Entitlement, scope: CampaignScope) -> bool:
    """True when an entitlement is covered by the campaign scope."""
    source_ids = scope.source_id_set()
    if source_ids is not None and entitlement.source_id not in source_ids:
        return False
    return not (
        scope.entitlement_types and entitlement.entitlement_type not in scope.entitlement_types
    )


async def estimate_items(db: AsyncSession, scope: CampaignScope) -> dict[str, Any]:
    """Count held (identity, entitlement) pairs in a scope without writing anything.

    Powers the wizard's "estimated items" preview; the real generation may differ slightly if
    access changes between the estimate and the generate call.
    """
    source_ids = scope.source_id_set()
    entitlement_query = select(Entitlement.id)
    if source_ids is not None:
        entitlement_query = entitlement_query.where(Entitlement.source_id.in_(source_ids))
    if scope.entitlement_types:
        entitlement_query = entitlement_query.where(
            Entitlement.entitlement_type.in_(scope.entitlement_types)
        )
    scoped = set((await db.execute(entitlement_query)).scalars().all())
    if not scoped:
        return {"total": 0, "identities": 0, "sources": 0}

    junction_query = (
        select(Account.identity_id, Entitlement.id, Entitlement.source_id)
        .join(Account.entitlements)
        .where(Account.identity_id.is_not(None), Entitlement.id.in_(scoped))
    )
    if scope.identity_ids:
        junction_query = junction_query.where(Account.identity_id.in_(scope.identity_ids))
    junction = (await db.execute(junction_query)).all()
    pairs = {(int(identity_id), int(entitlement_id)) for identity_id, entitlement_id, _ in junction}
    identities = {identity_id for identity_id, _ in pairs}
    sources = {int(source_id) for _, _, source_id in junction}
    return {"total": len(pairs), "identities": len(identities), "sources": len(sources)}


async def generate_items(
    db: AsyncSession, campaign: Campaign, *, replace_pending: bool = True
) -> dict[str, int]:
    """Create one item per (identity, entitlement) pair the identity currently holds.

    Idempotent per campaign: existing items are kept (their decisions are never discarded) and
    only *pending* ones may be replaced, so regenerating an active campaign never loses work.
    """
    scope = CampaignScope.model_validate(campaign.scope or {})
    source_ids = scope.source_id_set()

    entitlement_query = select(Entitlement.id)
    if source_ids is not None:
        entitlement_query = entitlement_query.where(Entitlement.source_id.in_(source_ids))
    if scope.entitlement_types:
        entitlement_query = entitlement_query.where(
            Entitlement.entitlement_type.in_(scope.entitlement_types)
        )
    scoped = set((await db.execute(entitlement_query)).scalars().all())
    if not scoped:
        return {"generated": 0, "total": 0, "replaced_pending": 0}

    # One query over the junction instead of per-account lookups: no N+1 during generation.
    junction_query = (
        select(Account.identity_id, Entitlement.id)
        .join(Account.entitlements)
        .where(Account.identity_id.is_not(None), Entitlement.id.in_(scoped))
    )
    if scope.identity_ids:
        junction_query = junction_query.where(Account.identity_id.in_(scope.identity_ids))
    junction = (await db.execute(junction_query)).all()
    pairs = {(int(identity_id), int(entitlement_id)) for identity_id, entitlement_id in junction}

    existing = {
        (int(item.identity_id), int(item.entitlement_id)): item
        for item in (
            await db.execute(select(CampaignItem).where(CampaignItem.campaign_id == campaign.id))
        ).scalars()
    }

    replaced = 0
    if replace_pending:
        for key, item in existing.items():
            if item.decision == "pending" and key not in pairs:
                await db.delete(item)
                replaced += 1
        existing = {
            key: item
            for key, item in existing.items()
            if key in pairs or item.decision != "pending"
        }

    generated = 0
    new_items: list[CampaignItem] = []
    for identity_id, entitlement_id in sorted(pairs):
        if (identity_id, entitlement_id) in existing:
            continue
        item = CampaignItem(
            campaign_id=campaign.id,
            identity_id=identity_id,
            entitlement_id=entitlement_id,
        )
        db.add(item)
        new_items.append(item)
        generated += 1
    await db.flush()
    # Phase H: a reviewer's own items are auto-reassigned to the manager or locked.
    from app.services.independence import apply_generation_rules

    for item in new_items:
        await apply_generation_rules(db, item, campaign)
    total = len(existing) + generated - replaced
    return {"generated": generated, "total": total, "replaced_pending": replaced}


async def start_campaign(db: AsyncSession, campaign: Campaign) -> Campaign:
    """Move a draft to active; a campaign with nothing to review cannot start.

    Phase P: a multi-stage campaign seeds the first stage's pending decision rows here; a legacy
    campaign (no stage rows) skips that entirely.
    """
    if campaign.status != "draft":
        raise CampaignError(409, f"Cannot start a {campaign.status} campaign")
    if not campaign.items:
        raise CampaignError(409, "Generate review items before starting the campaign")
    campaign.status = "active"
    await db.flush()
    from app.services import campaign_stages as stage_engine

    await stage_engine.seed_stage_decisions(db, campaign)
    return campaign


async def complete_campaign(db: AsyncSession, campaign: Campaign) -> Campaign:
    """Close an active campaign, pending items or not (the explicit admin action)."""
    if campaign.status not in ("active", "draft"):
        raise CampaignError(409, f"Cannot complete a {campaign.status} campaign")
    campaign.status = "completed"
    campaign.completed_at = utcnow()
    await db.flush()
    return campaign


async def cancel_campaign(db: AsyncSession, campaign: Campaign) -> Campaign:
    """Cancel an open campaign; the record and its decisions are kept for the report."""
    if campaign.status in ("completed", "cancelled"):
        raise CampaignError(409, f"Cannot cancel a {campaign.status} campaign")
    campaign.status = "cancelled"
    campaign.completed_at = utcnow()
    await db.flush()
    return campaign


async def reopen_as_draft(db: AsyncSession, campaign: Campaign) -> Campaign:
    """Return a cancelled campaign to draft so its scope can be corrected."""
    if campaign.status != "cancelled":
        raise CampaignError(409, f"Cannot reopen a {campaign.status} campaign")
    campaign.status = "draft"
    campaign.completed_at = None
    await db.flush()
    return campaign


async def update_draft(db: AsyncSession, campaign: Campaign, payload: CampaignUpdate) -> Campaign:
    """Edit a campaign's metadata; only a draft may change."""
    if campaign.status != "draft":
        raise CampaignError(409, "Only draft campaigns can be edited")
    if payload.name is not None:
        campaign.name = payload.name
    if payload.description is not None:
        campaign.description = payload.description
    if payload.reviewer_identity_id is not None:
        campaign.reviewer_identity_id = payload.reviewer_identity_id
    if payload.due_at is not None:
        campaign.due_at = payload.due_at
    if payload.scope is not None:
        campaign.scope = payload.scope.model_dump()
    if payload.revoke_route is not None:
        campaign.revoke_route = payload.revoke_route
    if payload.route_other_identity_id is not None:
        campaign.route_other_identity_id = payload.route_other_identity_id
    if payload.allow_self_review is not None:
        campaign.allow_self_review = payload.allow_self_review
    if payload.reminder_policy is not None:
        campaign.reminder_policy = payload.reminder_policy
    # Phase P: replace the stage list wholesale (None = untouched; [] = back to single-stage).
    if payload.stages is not None:
        from app.services import campaign_stages as stage_engine

        stage_engine.replace_stages(campaign, payload.stages)
    await db.flush()
    return campaign


async def get_item(db: AsyncSession, campaign: Campaign, item_id: int) -> CampaignItem:
    """Load an item that belongs to the given campaign."""
    item = await db.get(CampaignItem, item_id)
    if item is None or item.campaign_id != campaign.id:
        raise CampaignError(404, "Review item not found")
    return item


def ensure_can_decide(
    campaign: Campaign, *, is_admin: bool, reviewer_identity_id: int | None
) -> None:
    """Only an admin or the assigned reviewer may decide; both are enforced server-side."""
    if is_admin:
        return
    if (
        campaign.reviewer_identity_id is None
        or campaign.reviewer_identity_id != reviewer_identity_id
    ):
        raise CampaignError(403, "You are not the reviewer for this campaign")


async def decide_item(
    db: AsyncSession,
    campaign: Campaign,
    item: CampaignItem,
    *,
    decision: str,
    comment: str | None,
    actor: str,
) -> Campaign:
    """Record a decision, then auto-complete the campaign when nothing is pending.

    Phase H: a ``revoked`` decision opens a remediation task (routed to a technician), and
    the decision closes the item's open reminder states.

    Phase P: a campaign with stage rows runs the stage engine instead — an approve advances the
    item's stage (the item columns stay ``pending`` until the final stage approves), a revoke at
    any stage wins immediately through the very same code path below. A campaign without stage
    rows reaches none of that and behaves exactly as before.
    """
    if campaign.status != "active":
        raise CampaignError(409, f"Cannot decide items in a {campaign.status} campaign")
    if item.decision != "pending":
        raise CampaignError(409, f"Item already {item.decision}")
    if decision == "revoked" and not (comment or "").strip():
        raise CampaignError(400, "A comment is required to revoke access")
    from app.services import campaign_stages as stage_engine

    if stage_engine.is_multi_stage(campaign):
        # A revoke wins immediately; an approve advances and only the final approval completes.
        await stage_engine.decide_at_stage(
            db,
            campaign,
            item,
            decision=decision,
            comment=comment,
            actor=actor,
        )
        if decision != "revoked" and item.decision == "pending":
            # Still travelling: no item-level decision yet, but close stale reminder states.
            from app.services.policies import close_all_for_reference

            await close_all_for_reference(db, reference_type="campaign_item", reference_id=item.id)
            remaining = await db.scalar(
                select(CampaignItem.id)
                .where(CampaignItem.campaign_id == campaign.id, CampaignItem.decision == "pending")
                .limit(1)
            )
            if remaining is None:
                campaign.status = "completed"
                campaign.completed_at = utcnow()
                await db.flush()
            return campaign
    item.decision = decision
    item.comment = (comment or "").strip() or None
    item.decided_at = utcnow()
    item.decided_by = actor
    await db.flush()
    if decision == "revoked":
        from app.services.remediation import open_task_for_item

        await open_task_for_item(db, campaign, item, actor=actor)
    from app.services.policies import close_all_for_reference

    await close_all_for_reference(db, reference_type="campaign_item", reference_id=item.id)

    remaining = await db.scalar(
        select(CampaignItem.id)
        .where(CampaignItem.campaign_id == campaign.id, CampaignItem.decision == "pending")
        .limit(1)
    )
    if remaining is None:
        campaign.status = "completed"
        campaign.completed_at = utcnow()
        await db.flush()
    return campaign


def _assignee_matches(reviewer_identity_id: int | None):
    """The effective assignee is the per-item assignee when set, else the campaign reviewer."""
    if reviewer_identity_id is None:
        return false()
    return or_(
        CampaignItem.assignee_identity_id == reviewer_identity_id,
        and_(
            CampaignItem.assignee_identity_id.is_(None),
            Campaign.reviewer_identity_id == reviewer_identity_id,
        ),
    )


async def reviewer_queue(
    db: AsyncSession,
    *,
    reviewer_identity_id: int | None,
    is_admin: bool,
    campaign_id: int | None = None,
    limit: int = 200,
    offset: int = 0,
) -> dict[str, Any]:
    """Pending items the current user may decide, with identity/entitlement/source context."""
    if not is_admin and reviewer_identity_id is None:
        return {"items": [], "total": 0, "campaigns": 0}

    query = (
        select(CampaignItem)
        .join(Campaign, Campaign.id == CampaignItem.campaign_id)
        .where(Campaign.status == "active", CampaignItem.decision == "pending")
    )
    if not is_admin:
        query = query.where(_assignee_matches(reviewer_identity_id))
    if campaign_id is not None:
        query = query.where(CampaignItem.campaign_id == campaign_id)

    count_query = (
        select(func.count())
        .select_from(CampaignItem)
        .join(Campaign, Campaign.id == CampaignItem.campaign_id)
        .where(Campaign.status == "active", CampaignItem.decision == "pending")
    )
    if not is_admin:
        count_query = count_query.where(_assignee_matches(reviewer_identity_id))
    if campaign_id is not None:
        count_query = count_query.where(CampaignItem.campaign_id == campaign_id)
    total = int(await db.scalar(count_query) or 0)
    rows = (
        (
            await db.execute(
                query.order_by(CampaignItem.campaign_id, CampaignItem.id)
                .limit(limit)
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )
    campaigns = {item.campaign_id for item in rows}
    campaign_rows = (
        (
            await db.execute(
                select(Campaign)
                .where(Campaign.id.in_(campaigns))
                .options(selectinload(Campaign.items))
            )
        )
        .scalars()
        .all()
        if campaigns
        else []
    )
    by_id = {row.id: row for row in campaign_rows}

    source_label = await source_names(db)
    items = []
    for item in rows:
        parent = by_id.get(item.campaign_id)
        items.append(
            {
                "campaign_id": item.campaign_id,
                "campaign_name": parent.name if parent else f"#{item.campaign_id}",
                "campaign_status": parent.status if parent else "unknown",
                "campaign_due_at": parent.due_at if parent else None,
                "item": item,
                "source_names": source_label,
            }
        )
    return {"items": items, "total": total, "campaigns": len(campaigns)}


async def queue_counts(
    db: AsyncSession, *, reviewer_identity_id: int | None, is_admin: bool
) -> dict[str, int]:
    """Badge counts: pending items, distinct campaigns, and how many are due within a week."""
    query = (
        select(CampaignItem.id, Campaign.id, Campaign.due_at)
        .join(Campaign, Campaign.id == CampaignItem.campaign_id)
        .where(Campaign.status == "active", CampaignItem.decision == "pending")
    )
    if not is_admin:
        query = query.where(_assignee_matches(reviewer_identity_id))
    rows = (await db.execute(query)).all()
    horizon = utcnow() + timedelta(days=DUE_SOON_DAYS)
    due_soon = sum(1 for _, _, due_at in rows if isinstance(due_at, datetime) and due_at <= horizon)
    return {"pending": len(rows), "campaigns": len({row[1] for row in rows}), "due_soon": due_soon}


def to_csv(rows: list[dict[str, Any]]) -> str:
    """Render campaign decisions as CSV text."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "campaign",
            "identity",
            "source",
            "entitlement",
            "entitlement_type",
            "decision",
            "comment",
            "decided_at",
            "decided_by",
        ]
    )
    for row in rows:
        decided_at = row.get("decided_at")
        writer.writerow(
            [
                row.get("campaign"),
                row.get("identity"),
                row.get("source"),
                row.get("entitlement"),
                row.get("entitlement_type"),
                row.get("decision"),
                row.get("comment") or "",
                decided_at.isoformat() if isinstance(decided_at, datetime) else "",
                row.get("decided_by") or "",
            ]
        )
    return buffer.getvalue()


def validate_status(status: str) -> str:
    """Return a known status or raise 422."""
    if status not in CAMPAIGN_STATUSES:
        raise CampaignError(422, f"Status must be one of {CAMPAIGN_STATUSES}")
    return status
