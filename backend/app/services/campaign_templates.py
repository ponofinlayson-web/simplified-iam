"""Campaign template service: scheduled/manager-grouped campaign runs (Phase J).

A template run is idempotent per ``(template_id, scheduled_for)``: the run row is inserted
with that unique key *before* any campaign is created, so a second scheduler tick in the same
window is a no-op (the claims on campaign items and the outbox then guarantee the rows).
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.models.account import Account
from app.models.campaign import Campaign, CampaignItem
from app.models.campaign_template import CampaignTemplate, CampaignTemplateRun
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.models.mixins import utcnow
from app.schemas.campaign import CampaignScope
from app.services import campaign_service
from app.services.campaign_errors import CampaignError
from app.services.recurrence import compute_next_run

logger = logging.getLogger("simplified-iam.templates")


def run_now_key(now: datetime) -> datetime:
    """A deterministic idempotency key for a manual "Run now" (one per minute)."""
    return now.replace(second=0, microsecond=0)


async def _scoped_identity_ids(db: AsyncSession, scope: CampaignScope) -> set[int]:
    """Identity ids holding at least one in-scope entitlement (or the explicit pin)."""
    source_ids = scope.source_id_set()
    ent_query = select(Entitlement.id)
    if source_ids is not None:
        ent_query = ent_query.where(Entitlement.source_id.in_(source_ids))
    if scope.entitlement_types:
        ent_query = ent_query.where(Entitlement.entitlement_type.in_(scope.entitlement_types))
    scoped = set((await db.execute(ent_query)).scalars().all())
    if not scoped:
        return set()
    junction = (
        select(Account.identity_id)
        .join(Account.entitlements)
        .where(Account.identity_id.is_not(None), Entitlement.id.in_(scoped))
    )
    if scope.identity_ids:
        junction = junction.where(Account.identity_id.in_(scope.identity_ids))
    return {int(row[0]) for row in (await db.execute(junction)).all()}


async def _identity_names(db: AsyncSession, ids: set[int]) -> dict[int, str]:
    if not ids:
        return {}
    rows = await db.execute(
        select(Identity.id, Identity.display_name, Identity.username).where(Identity.id.in_(ids))
    )
    return {row.id: row.display_name or row.username for row in rows}


async def _manager_map(db: AsyncSession, ids: set[int]) -> dict[int, int | None]:
    if not ids:
        return {}
    rows = await db.execute(
        select(Identity.id, Identity.manager_identity_id).where(Identity.id.in_(ids))
    )
    return {row.id: row.manager_identity_id for row in rows}


async def _create_campaign(
    db: AsyncSession,
    template: CampaignTemplate,
    run: CampaignTemplateRun,
    *,
    name: str,
    reviewer_identity_id: int | None,
    identity_ids: list[int],
    moment: datetime,
) -> tuple[Campaign, dict[str, Any]]:
    """Create one campaign for a run, generate its items, start it (when it has any)."""
    scope = dict(template.scope or {})
    scope["identity_ids"] = sorted(identity_ids)
    campaign = Campaign(
        name=name,
        description=template.description,
        status="draft",
        scope=scope,
        reviewer_identity_id=reviewer_identity_id,
        due_at=moment + timedelta(days=template.due_in_days),
        created_by=template.created_by,
        template_id=template.id,
        template_run_id=run.id,
        reminder_days_before=template.reminder_days_before,
    )
    db.add(campaign)
    await db.flush()
    generated = await campaign_service.generate_items(db, campaign)
    started = False
    if generated["total"] > 0 and template.start_enabled:
        # Set the status directly: ``start_campaign`` reads ``campaign.items``, which is not
        # loaded on this freshly-created object and would trigger a lazy (greenlet) load.
        campaign.status = "active"
        await db.flush()
        started = True
    pending = int(
        await db.scalar(
            select(func.count())
            .select_from(CampaignItem)
            .where(CampaignItem.campaign_id == campaign.id, CampaignItem.decision == "pending")
        )
        or 0
    )
    names = await _identity_names(db, {reviewer_identity_id} if reviewer_identity_id else set())
    reviewer = names.get(reviewer_identity_id) if reviewer_identity_id else None
    return campaign, {
        "id": campaign.id,
        "name": campaign.name,
        "reviewer": reviewer,
        "items": generated["total"],
        "pending": pending,
        "started": started,
    }


async def run_template(
    db: AsyncSession,
    template: CampaignTemplate,
    *,
    now: datetime | None = None,
    scheduled_for: datetime | None = None,
) -> CampaignTemplateRun:
    """Execute one template run, idempotently. Returns the (possibly pre-existing) run."""
    moment = now or utcnow()
    scheduled = scheduled_for or template.next_run_at or moment

    # Fast path: a slot is claimed once, so an already-seen (template, scheduled_for) returns
    # the existing run without touching the session.
    existing = await db.scalar(
        select(CampaignTemplateRun).where(
            CampaignTemplateRun.template_id == template.id,
            CampaignTemplateRun.scheduled_for == scheduled,
        )
    )
    if existing is not None:
        return existing

    run = CampaignTemplateRun(
        template_id=template.id,
        scheduled_for=scheduled,
        started_at=moment,
        status="running",
        summary={},
    )
    try:
        async with db.begin_nested():
            db.add(run)
            await db.flush()
    except IntegrityError:
        # A concurrent tick claimed the slot between the pre-check and the insert.
        existing = await db.scalar(
            select(CampaignTemplateRun).where(
                CampaignTemplateRun.template_id == template.id,
                CampaignTemplateRun.scheduled_for == scheduled,
            )
        )
        return existing  # type: ignore[return-value]

    # Claim the slot *and* advance the schedule in one commit, before any campaign is created,
    # so a concurrent tick sees the new slot and the idempotency key is durable.
    run_id = run.id
    template.last_run_at = moment
    template.next_run_at = compute_next_run(moment, template.recurrence, template.recurrence_day)
    await db.commit()

    try:
        campaigns, skipped = await _build_campaigns(db, template, run, moment)
        await _finish_run(db, run, "completed", campaigns=campaigns, skipped=skipped)
        await append_audit(
            db,
            actor="system",
            action="template.run",
            entity_type="campaign_template_run",
            entity_id=run.id,
            details={
                "template_id": template.id,
                "template_name": template.name,
                "scheduled_for": scheduled.isoformat(),
                "campaigns": len(campaigns),
            },
        )
        await db.commit()
        await db.refresh(run)
        return run
    except Exception as exc:  # noqa: BLE001 - record the failure; the slot is already claimed
        await db.rollback()
        failed = await db.get(CampaignTemplateRun, run_id)
        if failed is not None:
            failed.status = "failed"
            failed.finished_at = utcnow()
            failed.summary = {
                "campaigns": [],
                "skipped_identities": [],
                "error": str(exc) or exc.__class__.__name__,
            }
            await db.commit()
        raise


async def _build_campaigns(
    db: AsyncSession, template: CampaignTemplate, run: CampaignTemplateRun, moment: datetime
) -> tuple[list[dict[str, Any]], list[int]]:
    """Create the campaigns for a run and return ``(summaries, skipped_identity_ids)``."""
    scope = CampaignScope.model_validate(template.scope or {})
    identity_ids = await _scoped_identity_ids(db, scope)
    campaigns: list[dict[str, Any]] = []
    skipped: list[int] = []

    if template.reviewer_mode == "manager":
        managers = await _manager_map(db, identity_ids)
        by_manager: dict[int, list[int]] = {}
        orphans: list[int] = []
        for identity_id in identity_ids:
            manager_id = managers.get(identity_id)
            if manager_id is None:
                orphans.append(identity_id)
            else:
                by_manager.setdefault(manager_id, []).append(identity_id)
        names = await _identity_names(db, set(by_manager) | set(orphans))
        for manager_id, team in sorted(by_manager.items()):
            manager_name = names.get(manager_id, f"#{manager_id}")
            _, summary = await _create_campaign(
                db,
                template,
                run,
                name=f"{template.name} — {manager_name}'s team",
                reviewer_identity_id=manager_id,
                identity_ids=team,
                moment=moment,
            )
            campaigns.append(summary)
        if orphans:
            if template.fallback_reviewer_identity_id is not None:
                fallback_name = names.get(template.fallback_reviewer_identity_id)
                _, summary = await _create_campaign(
                    db,
                    template,
                    run,
                    name=f"{template.name} — {fallback_name or 'fallback'}",
                    reviewer_identity_id=template.fallback_reviewer_identity_id,
                    identity_ids=orphans,
                    moment=moment,
                )
                campaigns.append(summary)
            else:
                skipped = sorted(orphans)
    else:
        if template.reviewer_identity_id is None:
            raise CampaignError(422, "A fixed-reviewer template needs a reviewer")
        _, summary = await _create_campaign(
            db,
            template,
            run,
            name=template.name,
            reviewer_identity_id=template.reviewer_identity_id,
            identity_ids=sorted(identity_ids),
            moment=moment,
        )
        campaigns.append(summary)
    return campaigns, skipped


async def _finish_run(
    db: AsyncSession,
    run: CampaignTemplateRun,
    status: str,
    *,
    campaigns: list[dict[str, Any]],
    skipped: list[int],
    error: str | None = None,
) -> None:
    run.status = status
    run.finished_at = utcnow()
    run.summary = {"campaigns": campaigns, "skipped_identities": skipped}
    if error:
        run.summary["error"] = error
    await db.flush()


async def due_templates(db: AsyncSession, *, now: datetime | None = None) -> int:
    """Run active templates whose ``next_run_at`` is due. Returns the number started."""
    moment = now or utcnow()
    due = (
        (
            await db.execute(
                select(CampaignTemplate).where(
                    CampaignTemplate.is_active.is_(True),
                    CampaignTemplate.next_run_at.is_not(None),
                    CampaignTemplate.next_run_at <= moment,
                )
            )
        )
        .scalars()
        .all()
    )
    started = 0
    for template in due:
        await run_template(db, template, now=moment, scheduled_for=template.next_run_at)
        started += 1
    if not started:
        await db.rollback()
    return started


async def validate_identities(
    db: AsyncSession, *, reviewer_identity_id: int | None, fallback_identity_id: int | None
) -> None:
    """Ensure the reviewer / fallback identities exist (422 otherwise)."""
    ids = {i for i in (reviewer_identity_id, fallback_identity_id) if i is not None}
    if not ids:
        return
    found = set((await db.execute(select(Identity.id).where(Identity.id.in_(ids)))).scalars().all())
    missing = ids - found
    if missing:
        raise CampaignError(422, f"Unknown identity id(s): {sorted(missing)}")


async def template_out(db: AsyncSession, template: CampaignTemplate) -> dict[str, Any]:
    """Serialize a template with reviewer/fallback display names."""
    name_ids = {
        i
        for i in (template.reviewer_identity_id, template.fallback_reviewer_identity_id)
        if i is not None
    }
    names = await _identity_names(db, name_ids)
    return {
        "id": template.id,
        "name": template.name,
        "description": template.description,
        "scope": dict(template.scope or {}),
        "reviewer_mode": template.reviewer_mode,
        "reviewer_identity_id": template.reviewer_identity_id,
        "reviewer_name": names.get(template.reviewer_identity_id)
        if template.reviewer_identity_id
        else None,
        "fallback_reviewer_identity_id": template.fallback_reviewer_identity_id,
        "fallback_reviewer_name": names.get(template.fallback_reviewer_identity_id)
        if template.fallback_reviewer_identity_id
        else None,
        "due_in_days": template.due_in_days,
        "reminder_days_before": template.reminder_days_before,
        "on_due": template.on_due,
        "recurrence": template.recurrence,
        "recurrence_day": template.recurrence_day,
        "start_enabled": template.start_enabled,
        "is_active": template.is_active,
        "next_run_at": template.next_run_at,
        "last_run_at": template.last_run_at,
        "created_by": template.created_by,
        "created_at": template.created_at,
        "updated_at": template.updated_at,
    }


def run_out(run: CampaignTemplateRun) -> dict[str, Any]:
    """Serialize a template run."""
    return {
        "id": run.id,
        "template_id": run.template_id,
        "scheduled_for": run.scheduled_for,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "status": run.status,
        "summary": dict(run.summary or {}),
    }


def _next_run_for(
    recurrence: str, recurrence_day: int | None, *, now: datetime, one_shot: datetime | None
) -> datetime | None:
    """The initial ``next_run_at``: a computed recurrence, or the one-shot date."""
    if recurrence == "none":
        return one_shot
    return compute_next_run(now, recurrence, recurrence_day)


async def create_template(
    db: AsyncSession,
    template: CampaignTemplate,
    *,
    now: datetime | None = None,
) -> CampaignTemplate:
    """Validate and create a template, computing its initial ``next_run_at``."""
    moment = now or utcnow()
    await validate_identities(
        db,
        reviewer_identity_id=template.reviewer_identity_id,
        fallback_identity_id=template.fallback_reviewer_identity_id,
    )
    template.next_run_at = _next_run_for(
        template.recurrence, template.recurrence_day, now=moment, one_shot=template.next_run_at
    )
    db.add(template)
    await db.flush()
    return template


async def update_template(
    db: AsyncSession,
    template: CampaignTemplate,
    *,
    name: str | None,
    description: str | None,
    scope: dict[str, Any] | None,
    reviewer_mode: str | None,
    reviewer_identity_id: int | None,
    fallback_reviewer_identity_id: int | None,
    due_in_days: int | None,
    reminder_days_before: list[int] | None,
    on_due: str | None,
    recurrence: str | None,
    recurrence_day: int | None,
    start_enabled: bool | None,
    is_active: bool | None,
    next_run_at: datetime | None,
    now: datetime | None = None,
) -> CampaignTemplate:
    """Apply an update and recompute ``next_run_at`` when the schedule changed."""
    moment = now or utcnow()
    reviewer = (
        template.reviewer_identity_id if reviewer_identity_id is None else reviewer_identity_id
    )
    fallback = (
        template.fallback_reviewer_identity_id
        if fallback_reviewer_identity_id is None
        else fallback_reviewer_identity_id
    )
    await validate_identities(db, reviewer_identity_id=reviewer, fallback_identity_id=fallback)
    if name is not None:
        template.name = name
    if description is not None:
        template.description = description
    if scope is not None:
        template.scope = scope
    if reviewer_mode is not None:
        template.reviewer_mode = reviewer_mode
    template.reviewer_identity_id = reviewer
    template.fallback_reviewer_identity_id = fallback
    if due_in_days is not None:
        template.due_in_days = due_in_days
    if reminder_days_before is not None:
        template.reminder_days_before = reminder_days_before
    if on_due is not None:
        template.on_due = on_due
    if recurrence is not None:
        template.recurrence = recurrence
    if recurrence_day is not None:
        template.recurrence_day = recurrence_day
    if start_enabled is not None:
        template.start_enabled = start_enabled
    if is_active is not None:
        template.is_active = is_active
    effective_recurrence = template.recurrence
    effective_day = template.recurrence_day
    # A one-shot's next_run_at is directly editable; a recurrence is always recomputed.
    template.next_run_at = _next_run_for(
        effective_recurrence,
        effective_day,
        now=moment,
        one_shot=next_run_at if next_run_at is not None else template.next_run_at,
    )
    await db.flush()
    return template


async def manual_run(
    db: AsyncSession, template: CampaignTemplate, *, now: datetime | None = None
) -> CampaignTemplateRun:
    """Run a template once, now, idempotently per minute."""
    moment = now or utcnow()
    return await run_template(db, template, now=moment, scheduled_for=run_now_key(moment))
