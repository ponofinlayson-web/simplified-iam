"""Certification notifications: campaign lifecycle mail, driven by the scheduler.

``notify`` (in :mod:`app.services.email.outbox`) is the generic path every later phase reuses;
this module only decides *who* is told *what* and *when*. The scheduler calls
``scan_campaigns(db)`` once per tick: one grouped query for active campaigns with a due date or
an overdue state, no per-campaign item queries.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.models.campaign import Campaign, CampaignItem
from app.models.campaign_template import CampaignTemplate
from app.models.identity import Identity
from app.models.mixins import utcnow
from app.models.user import User
from app.services.email.outbox import NotifyResult, notify
from app.services.email.settings_service import notification_settings

logger = logging.getLogger("simplified-iam.email.notifications")

TEMPLATE_LAUNCHED = "campaign_launched"
TEMPLATE_REMINDER = "campaign_reminder"
TEMPLATE_OVERDUE = "campaign_overdue"
TEMPLATE_COMPLETED = "campaign_completed"
TEMPLATE_CANCELLED = "campaign_cancelled"


async def _reviewer_identity(db: AsyncSession, campaign: Campaign) -> Identity | None:
    if campaign.reviewer_identity_id is None:
        return None
    return await db.get(Identity, campaign.reviewer_identity_id)


def _creator_name(campaign: Campaign) -> str:
    return campaign.created_by or "there"


def scope_summary(scope: dict[str, Any] | None) -> str:
    """A short human description of a campaign scope for the mail body."""
    scope = scope or {}
    if scope.get("all_sources", True) and not scope.get("entitlement_types"):
        return "All sources, all entitlement types"
    parts: list[str] = []
    if scope.get("source_ids"):
        parts.append(f"{len(scope['source_ids'])} source(s)")
    else:
        parts.append("all sources")
    if scope.get("entitlement_types"):
        parts.append(" / ".join(str(item) for item in scope["entitlement_types"]))
    return ", ".join(parts)


async def _stats(db: AsyncSession, campaign: Campaign) -> dict[str, int | float]:
    rows = (
        await db.execute(
            select(CampaignItem.decision, func.count())
            .where(CampaignItem.campaign_id == campaign.id)
            .group_by(CampaignItem.decision)
        )
    ).all()
    counts = {"pending": 0, "approved": 0, "revoked": 0}
    for decision, count in rows:
        counts[decision] = int(count)
    total = sum(counts.values())
    decided = total - counts["pending"]
    return {
        "total": total,
        "decided": decided,
        "approved": counts["approved"],
        "revoked": counts["revoked"],
        "completion_percent": round(100 * decided / total, 1) if total else 0.0,
    }


def _base_context(campaign: Campaign, reviewer: Identity | None) -> dict[str, Any]:
    return {
        "campaign_id": campaign.id,
        "campaign_name": campaign.name,
        "reviewer_name": (reviewer.display_name or reviewer.username) if reviewer else None,
        "due_at": campaign.due_at.isoformat() if campaign.due_at else None,
        "scope_summary": scope_summary(campaign.scope),
    }


def _instance_key(campaign: Campaign) -> str:
    """Identify the campaign *instance*, not only its numeric id.

    SQLite reuses a row id after a delete, so ``(template, reference_id, address)`` alone would
    make a new campaign look like a duplicate of a deleted one and swallow its launch mail.
    ``created_at`` is immutable and unique per instance.
    """
    return campaign.created_at.isoformat() if campaign.created_at else "-"


async def notify_campaign_launched(db: AsyncSession, campaign: Campaign) -> list[NotifyResult]:
    """One message per reviewer of a campaign that just went active."""
    if campaign.status != "active":
        return []
    settings = await notification_settings(db)
    if not settings.campaign_launched:
        return []
    reviewer = await _reviewer_identity(db, campaign)
    if reviewer is None:
        # No reviewer identity: nothing to address, and no row to skip — an audit note is enough.
        logger.info("Campaign %s has no reviewer identity; no launch mail", campaign.id)
        return []
    total = int(
        await db.scalar(
            select(func.count())
            .select_from(CampaignItem)
            .where(CampaignItem.campaign_id == campaign.id)
        )
        or 0
    )
    context = {**_base_context(campaign, reviewer), "item_count": total}
    result = await notify(
        db,
        reviewer,
        TEMPLATE_LAUNCHED,
        context,
        reference_type="campaign",
        reference_id=campaign.id,
        dedupe_extra=_instance_key(campaign),
        respect_settings=False,
    )
    return [result]


async def notify_campaign_closed(
    db: AsyncSession, campaign: Campaign, *, completed: bool
) -> list[NotifyResult]:
    """Creator mail for a completed or cancelled campaign, with its statistics."""
    settings = await notification_settings(db)
    if completed and not settings.campaign_completed:
        return []
    if not completed and not settings.campaign_cancelled:
        return []
    stats = await _stats(db, campaign)
    context = {
        "campaign_id": campaign.id,
        "campaign_name": campaign.name,
        "creator_name": _creator_name(campaign),
        "stats": stats,
        "scope_summary": scope_summary(campaign.scope),
        "due_at": campaign.due_at.isoformat() if campaign.due_at else None,
    }
    recipients = await creator_recipients(db, campaign)
    results: list[NotifyResult] = []
    for user in recipients:
        results.append(
            await notify(
                db,
                user,
                TEMPLATE_COMPLETED if completed else TEMPLATE_CANCELLED,
                context,
                reference_type="campaign",
                reference_id=campaign.id,
                dedupe_extra=_instance_key(campaign),
                respect_settings=False,
            )
        )
    return results


async def creator_recipients(db: AsyncSession, campaign: Campaign) -> list[User]:
    """The app users who may receive the creator mail (the creator, else the admins)."""
    name = campaign.created_by
    users: list[User] = []
    if name:
        users = list(
            (await db.execute(select(User).where(User.username == name, User.is_active.is_(True))))
            .scalars()
            .all()
        )
    if not users:
        users = list(
            (await db.execute(select(User).where(User.role == "admin", User.is_active.is_(True))))
            .scalars()
            .all()
        )
    return users


async def admin_recipients(db: AsyncSession) -> list[User]:
    return list(
        (await db.execute(select(User).where(User.role == "admin", User.is_active.is_(True))))
        .scalars()
        .all()
    )


async def _pending_counts(db: AsyncSession, campaign_ids: list[int]) -> dict[int, int]:
    if not campaign_ids:
        return {}
    rows = (
        await db.execute(
            select(CampaignItem.campaign_id, func.count())
            .where(
                CampaignItem.campaign_id.in_(campaign_ids),
                CampaignItem.decision == "pending",
            )
            .group_by(CampaignItem.campaign_id)
        )
    ).all()
    return {int(campaign_id): int(count) for campaign_id, count in rows}


async def _reminder_days_this_instance(
    db: AsyncSession, campaigns: list[Campaign]
) -> dict[int, set[int]]:
    """Reminder days already queued for *these* campaign instances.

    Keys carry the instance (``created_at``), so a reminder queued for a deleted campaign that
    reused the id cannot suppress this campaign's reminder.
    """
    from app.models.email import EmailMessage

    if not campaigns:
        return {}
    rows = (
        await db.execute(
            select(EmailMessage.reference_id, EmailMessage.dedupe_key).where(
                EmailMessage.reference_type == "campaign",
                EmailMessage.template_key == TEMPLATE_REMINDER,
            )
        )
    ).all()
    instances = {str(campaign.id): _instance_key(campaign) for campaign in campaigns}
    out: dict[int, set[int]] = {}
    for reference_id, dedupe_key in rows:
        if reference_id is None or not dedupe_key or reference_id not in instances:
            continue
        instance, _, day = dedupe_key.rpartition("#")
        if not instance.endswith(instances[reference_id]) or not day.isdigit():
            continue
        out.setdefault(int(reference_id), set()).add(int(day))
    return out


async def _templates_for(db: AsyncSession, campaign_ids: list[int]) -> dict[int, CampaignTemplate]:
    """Templates behind the given campaigns (campaigns without a template are absent)."""
    if not campaign_ids:
        return {}
    rows = (
        await db.execute(
            select(CampaignTemplate)
            .join(Campaign, Campaign.template_id == CampaignTemplate.id)
            .where(Campaign.id.in_(campaign_ids))
        )
    ).scalars()
    return {row.id: row for row in rows}


async def _auto_approve_campaign(
    db: AsyncSession, campaign: Campaign, template: CampaignTemplate, moment: datetime
) -> int:
    """Decide every pending item of a due campaign once, then complete it (Phase J).

    Returns the number of items decided. A second scan is a no-op because the campaign leaves
    the active set the moment it completes.
    """
    count = int(
        await db.scalar(
            select(func.count())
            .select_from(CampaignItem)
            .where(
                CampaignItem.campaign_id == campaign.id,
                CampaignItem.decision == "pending",
            )
        )
        or 0
    )
    if count:
        comment = f"Auto-approved at the due date ({template.name})"
        await db.execute(
            update(CampaignItem)
            .where(
                CampaignItem.campaign_id == campaign.id,
                CampaignItem.decision == "pending",
            )
            .values(
                decision="approved",
                comment=comment,
                decided_at=moment,
                decided_by="system:auto-approve",
            )
        )
    campaign.status = "completed"
    campaign.completed_at = moment
    await db.flush()
    await append_audit(
        db,
        actor="system:auto-approve",
        action="campaign.auto_approve",
        entity_type="campaign",
        entity_id=campaign.id,
        details={"count": count, "template": template.name},
    )
    return count


def _on_due_for(template: CampaignTemplate | None) -> str:
    return template.on_due if template is not None else "none"


async def scan_campaigns(db: AsyncSession, *, now: datetime | None = None) -> dict[str, int]:
    """Queue reminders, overdue notices, due-date actions and completion mail.

    One grouped query for active campaigns and one grouped pending-count query; reminders are
    deduplicated per ``(campaign, recipient, day)`` so a second tick queues nothing new. Phase J
    due-date actions run here: ``auto_approve`` decides the pending items once, ``escalate``
    overrides the global escalation toggle.
    """
    moment = now or utcnow()
    settings = await notification_settings(db)
    created = {"reminder": 0, "overdue": 0, "admin_overdue": 0}
    active = (
        (
            await db.execute(
                select(Campaign).where(Campaign.status == "active").order_by(Campaign.id)
            )
        )
        .scalars()
        .all()
    )
    if not active:
        return created
    campaign_ids = [campaign.id for campaign in active]
    pending = await _pending_counts(db, campaign_ids)
    already = await _reminder_days_this_instance(db, active)
    # Map campaign id → its template (a campaign without a template keeps today's behaviour).
    template_rows = await _templates_for(db, campaign_ids)
    templates_by_campaign = {
        campaign.id: template_rows[campaign.template_id]
        for campaign in active
        if campaign.template_id is not None and campaign.template_id in template_rows
    }
    for campaign in active:
        reviewer = await _reviewer_identity(db, campaign)
        if reviewer is None:
            continue
        count = pending.get(campaign.id, 0)
        if campaign.due_at is None:
            continue
        # Whole calendar-ish days: a due date at T+72h minus "now" is 2.999 days, which
        # truncates to 2 and would skip the "3 days left" reminder. Round instead.
        days_left = round((campaign.due_at - moment).total_seconds() / 86400)
        context = {
            **_base_context(campaign, reviewer),
            "pending_count": count,
            "days_before": max(0, days_left),
        }
        reminder_days = (
            campaign.reminder_days_before
            if campaign.reminder_days_before is not None
            else settings.reminder_days_before
        )
        if days_left >= 0 and settings.campaign_reminder:
            for day in reminder_days or []:
                if days_left == day and day not in already.get(campaign.id, set()):
                    result = await notify(
                        db,
                        reviewer,
                        TEMPLATE_REMINDER,
                        {**context, "days_before": day},
                        reference_type="campaign",
                        reference_id=campaign.id,
                        # Day stays the last segment: _sent_reminder_days parses that suffix.
                        dedupe_extra=f"{_instance_key(campaign)}#{day}",
                        respect_settings=False,
                    )
                    if not result.duplicate:
                        created["reminder"] += 1
        if days_left < 0:
            on_due = _on_due_for(templates_by_campaign.get(campaign.id))
            if on_due == "auto_approve":
                await _auto_approve_campaign(
                    db, campaign, templates_by_campaign[campaign.id], moment
                )
                continue
            escalate = on_due == "escalate"
            if settings.campaign_overdue:
                result = await notify(
                    db,
                    reviewer,
                    TEMPLATE_OVERDUE,
                    {**context, "days_before": 0},
                    reference_type="campaign",
                    reference_id=campaign.id,
                    dedupe_extra=f"{_instance_key(campaign)}#overdue",
                    respect_settings=False,
                )
                if not result.duplicate:
                    created["overdue"] += 1
            if settings.overdue_escalate_to_admins or escalate:
                admins = await admin_recipients(db)
                for admin in admins:
                    admin_result = await notify(
                        db,
                        admin,
                        TEMPLATE_OVERDUE,
                        {**context, "days_before": 0, "escalation": True},
                        reference_type="campaign",
                        reference_id=campaign.id,
                        dedupe_extra=f"{_instance_key(campaign)}#overdue-admin-{admin.id}",
                        respect_settings=False,
                    )
                    if not admin_result.duplicate:
                        created["admin_overdue"] += 1
    await db.flush()
    return created


async def sweep_completed_campaigns(db: AsyncSession) -> int:
    """Queue the creator mail for campaigns that closed since the last tick.

    A campaign can close without going through the admin endpoint (the last decision
    auto-completes it), so the scheduler looks for recently closed campaigns with no
    ``campaign_completed`` / ``campaign_cancelled`` row yet.
    """
    from app.models.email import EmailMessage

    closed = (
        (await db.execute(select(Campaign).where(Campaign.status.in_(("completed", "cancelled")))))
        .scalars()
        .all()
    )
    queued = 0
    for campaign in closed:
        template = TEMPLATE_COMPLETED if campaign.status == "completed" else TEMPLATE_CANCELLED
        instance = _instance_key(campaign)
        existing = await db.scalar(
            select(EmailMessage.id)
            .where(
                EmailMessage.reference_type == "campaign",
                EmailMessage.reference_id == str(campaign.id),
                EmailMessage.template_key == template,
                EmailMessage.dedupe_key.endswith(f":{instance}"),
            )
            .limit(1)
        )
        if existing is not None:
            continue
        results = await notify_campaign_closed(
            db, campaign, completed=campaign.status == "completed"
        )
        queued += sum(1 for item in results if item.row is not None and not item.duplicate)
    await db.flush()
    return queued


def due_soon(campaign: Campaign, days: int = 7, *, now: datetime | None = None) -> bool:
    """True when the campaign's due date is within ``days`` (used by the UI badge)."""
    if campaign.due_at is None:
        return False
    moment = now or utcnow()
    return moment <= campaign.due_at <= moment + timedelta(days=days)
