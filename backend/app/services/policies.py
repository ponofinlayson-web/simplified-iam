"""Notification policies — who, what, when, why — and the reminder scan.

Phase G's ``notify()`` (the outbox) stays the delivery path. This module adds the *policy*
layer on top: one row per event says how often to repeat, when to stop and when to escalate,
and :func:`notification_scan` applies it to every active reference (a campaign with pending
items per assignee, an open remediation task, a pending override) once per scheduler tick.

A reminder is identified by ``(event_key, reference_type, reference_id, recipient_user_id)``
and tracked in ``reminder_states``. Occurrence 1 is the initial notice; later occurrences are
"reminder N — due in X". Acting on the reference (a decision, a task done, an override decided)
closes the state so no further reminder is sent.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.settings import get_settings
from app.models.campaign import Campaign, CampaignItem
from app.models.identity import Identity
from app.models.mixins import utcnow
from app.models.notifications import (
    Notification,
    NotificationPolicy,
    NotificationTemplate,
    ReminderState,
    default_intro,
    default_policy,
    default_subject,
)
from app.models.remediation import RemediationTask
from app.models.routing import SelfApprovalOverride
from app.models.user import User
from app.services.email.outbox import NotifyResult, notify
from app.services.email.templates import format_utc

logger = logging.getLogger("simplified-iam.policies")

PLACEHOLDERS = (
    "{app_name}",
    "{recipient_name}",
    "{identity_name}",
    "{item_name}",
    "{source_name}",
    "{campaign_name}",
    "{due_date}",
    "{occurrence}",
    "{link}",
    "{pending_count}",
)

EVENT_LABELS = {
    "certification_review_pending": "Certification review pending",
    "certification_overdue": "Certification overdue",
    "remediation_open": "Remediation task open",
    "reassignment": "Review reassigned",
    "self_approval_override_pending": "Self-approval override pending",
    "access_request_approval_pending": "Access request approval pending",
    "access_request_fulfilment_pending": "Access request fulfilment pending",
}

PLACEHOLDER_HELP = {
    "{app_name}": "Application name",
    "{recipient_name}": "Who receives the message",
    "{identity_name}": "Person the item is about",
    "{item_name}": "Entitlement or task name",
    "{source_name}": "Source of the access",
    "{campaign_name}": "Campaign name",
    "{due_date}": "Due date, readable form",
    "{occurrence}": "Reminder number (1 = first)",
    "{link}": "Absolute link to the action",
    "{pending_count}": "Items still waiting",
}


# --------------------------------------------------------------------------------------------
# Schedule arithmetic
# --------------------------------------------------------------------------------------------


def _days_in_month(year: int, month: int) -> int:
    if month == 12:
        return 31
    next_month = datetime(year, month + 1, 1)
    return (next_month - timedelta(days=1)).day


def add_months(moment: datetime, months: int) -> datetime:
    """Add whole calendar months, clamping the day to the target month's length.

    ``relativedelta``-free on purpose (no new dependency): 31 Jan + 1 month → 28 Feb.
    """
    total = (moment.month - 1) + months
    year = moment.year + total // 12
    month = total % 12 + 1
    day = min(moment.day, _days_in_month(year, month))
    return moment.replace(year=year, month=month, day=day)


def next_due(moment: datetime, every: int, unit: str) -> datetime:
    """The next reminder time after ``moment`` for a policy's repeat interval."""
    count = max(1, int(every))
    if unit == "minutes":
        return moment + timedelta(minutes=count)
    if unit == "hours":
        return moment + timedelta(hours=count)
    if unit == "days":
        return moment + timedelta(days=count)
    if unit == "weeks":
        return moment + timedelta(weeks=count)
    if unit == "months":
        return add_months(moment, count)
    raise ValueError(f"Unknown repeat unit: {unit}")


def humanize_interval(every: int, unit: str) -> str:
    """``every 3 days`` / ``every 1 minute`` — used in the UI and the reminder line."""
    label = unit if every != 1 else unit[:-1]
    return f"every {every} {label}"


# --------------------------------------------------------------------------------------------
# Safe text rendering
# ---------------------------------------------------------------------------

_PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z0-9_]+)\}")


def safe_format(template: str, context: dict[str, Any]) -> str:
    """Render ``{placeholders}``; unknown placeholders become empty and never raise."""
    values = dict(context)

    def replace(match: re.Match[str]) -> str:
        value = values.get(match.group(1))
        if value is None:
            return ""
        text = str(value)
        # A value that itself looks like a placeholder must not be re-expanded.
        return text.replace("{", "").replace("}", "")

    return _PLACEHOLDER_RE.sub(replace, template or "")


def validate_subject(subject: str) -> str | None:
    """Return an error sentence when the subject contains a CR/LF (header injection), else None."""
    if "\r" in subject or "\n" in subject:
        return "The subject must not contain line breaks"
    return None


# --------------------------------------------------------------------------------------------
# Policy / template access
# -------------------------------------------------------------------------------------------


async def policies(db: AsyncSession) -> dict[str, NotificationPolicy]:
    rows = (await db.execute(select(NotificationPolicy))).scalars().all()
    return {row.event_key: row for row in rows}


async def templates(db: AsyncSession) -> dict[str, NotificationTemplate]:
    rows = (await db.execute(select(NotificationTemplate))).scalars().all()
    return {row.event_key: row for row in rows}


async def ensure_seeded(db: AsyncSession) -> None:
    """Create any missing policy/template rows from the defaults (idempotent, used at runtime)."""
    from app.models.notifications import POLICY_DEFAULTS

    have_policies = await policies(db)
    have_templates = await templates(db)
    for event_key, *_rest in POLICY_DEFAULTS:
        if event_key not in have_policies:
            db.add(NotificationPolicy(**default_policy(event_key)))
        if event_key not in have_templates:
            db.add(
                NotificationTemplate(
                    event_key=event_key,
                    subject=default_subject(event_key),
                    intro_text=default_intro(event_key),
                )
            )
    await db.flush()


async def policy_for(
    db: AsyncSession, event_key: str, override: dict[str, Any] | None = None
) -> NotificationPolicy:
    """The effective policy: a per-campaign/per-profile override wins over the stored row."""
    await ensure_seeded(db)
    row = (await policies(db)).get(event_key)
    if row is None:  # pragma: no cover - ensure_seeded creates every default event
        row = NotificationPolicy(**default_policy(event_key))
        db.add(row)
        await db.flush()
    if not override:
        return row
    merged = NotificationPolicy(
        event_key=event_key,
        enabled=bool(override.get("enabled", row.enabled)),
        repeat_every=int(override.get("repeat_every", row.repeat_every)),
        repeat_unit=str(override.get("repeat_unit", row.repeat_unit)),
        max_repeats=override.get("max_repeats", row.max_repeats),
        escalate_after_repeats=override.get("escalate_after_repeats", row.escalate_after_repeats),
        subject=str(override.get("subject", row.subject)),
        intro_text=str(override.get("intro_text", row.intro_text)),
    )
    return merged


async def template_for(db: AsyncSession, event_key: str) -> tuple[str, str]:
    """The (subject, intro) text for an event: the template row, else the seeded default."""
    rows = await templates(db)
    row = rows.get(event_key)
    if row is not None:
        return row.subject, row.intro_text
    return default_subject(event_key), default_intro(event_key)


@dataclass
class RenderedText:
    subject: str
    intro: str


def render_text(
    subject_template: str, intro_template: str, context: dict[str, Any]
) -> RenderedText:
    """Render the subject and intro for a policy with a context (unknown placeholders → empty)."""
    return RenderedText(
        subject=safe_format(subject_template, context).strip() or "Notification",
        intro=safe_format(intro_template, context).strip(),
    )


# --------------------------------------------------------------------------------------------
# Reminder scan
# -------------------------------------------------------------------------------------------


def app_base_url() -> str:
    return (get_settings().app_base_url or "http://localhost:8095").rstrip("/")


def action_link(reference_type: str, reference_id: int, *, campaign_id: int | None = None) -> str:
    """Absolute link to where the recipient acts on a reference."""
    base = app_base_url()
    if reference_type == "campaign_item":
        if campaign_id is not None:
            return f"{base}/campaigns/{campaign_id}"
        return f"{base}/reviews"
    if reference_type == "remediation_task":
        return f"{base}/remediation/{reference_id}"
    if reference_type == "self_approval_override":
        return f"{base}/approvals"
    if reference_type == "campaign":
        return f"{base}/reviews?campaign_id={reference_id}"
    return base


async def user_for_identity(db: AsyncSession, identity_id: int | None) -> User | None:
    """The application login linked to an identity, if any."""
    if identity_id is None:
        return None
    return await db.scalar(
        select(User).where(User.identity_id == identity_id, User.is_active.is_(True))
    )


async def admins(db: AsyncSession) -> list[User]:
    return list(
        (await db.execute(select(User).where(User.role == "admin", User.is_active.is_(True))))
        .scalars()
        .all()
    )


async def identity_name(db: AsyncSession, identity_id: int | None) -> str:
    if identity_id is None:
        return ""
    identity = await db.get(Identity, identity_id)
    if identity is None:
        return ""
    return identity.display_name or identity.username


async def _in_app(
    db: AsyncSession,
    *,
    user: User,
    kind: str,
    title: str,
    body: str,
    reference_type: str,
    reference_id: int,
    link: str,
) -> None:
    db.add(
        Notification(
            user_id=user.id,
            kind=kind,
            title=title[:255],
            body=body or "",
            reference_type=reference_type,
            reference_id=str(reference_id),
            link=link[:500],
        )
    )


async def _deliver(
    db: AsyncSession,
    *,
    event_key: str,
    reference_type: str,
    reference_id: int,
    recipient_identity: Identity | None,
    recipient_user: User | None,
    context: dict[str, Any],
    occurrence: int,
    dedupe_extra: str | None,
    policy: NotificationPolicy,
    subject_template: str,
    intro_template: str,
    link: str,
) -> list[NotifyResult]:
    """One occurrence: in-app row (when the recipient has a login) + mail through the outbox."""
    results: list[NotifyResult] = []
    rendered = render_text(subject_template, intro_template, context)
    subject = rendered.subject
    intro = rendered.intro
    is_reminder = occurrence > 1
    if is_reminder:
        interval = humanize_interval(policy.repeat_every, policy.repeat_unit)
        subject = f"Reminder {occurrence - 1}: {subject}"
        intro = f"This is reminder {occurrence - 1} ({interval}). {intro}"
    body_context = {
        **context,
        "intro": intro,
        "subject": subject,
        "link": link,
        "occurrence": occurrence,
    }
    target = recipient_user or recipient_identity
    if target is not None:
        result = await notify(
            db,
            target,
            "policy_message",
            body_context,
            reference_type=reference_type,
            reference_id=reference_id,
            dedupe_extra=dedupe_extra or f"occ{occurrence}",
            respect_settings=False,
        )
        results.append(result)
    if recipient_user is not None:
        await _in_app(
            db,
            user=recipient_user,
            kind=event_key,
            title=subject,
            body=intro,
            reference_type=reference_type,
            reference_id=reference_id,
            link=link,
        )
    return results


async def close_state(
    db: AsyncSession,
    *,
    event_key: str,
    reference_type: str,
    reference_id: int,
) -> int:
    """Close every open reminder state for a reference (acting stops the reminders)."""
    rows = (
        await db.execute(
            select(ReminderState).where(
                ReminderState.event_key == event_key,
                ReminderState.reference_type == reference_type,
                ReminderState.reference_id == reference_id,
                ReminderState.closed_at.is_(None),
            )
        )
    ).scalars()
    closed = 0
    for row in rows:
        row.closed_at = utcnow()
        closed += 1
    await db.flush()
    return closed


async def close_all_for_reference(
    db: AsyncSession, *, reference_type: str, reference_id: int
) -> int:
    """Close the reminder states of every event for a reference."""
    rows = (
        await db.execute(
            select(ReminderState).where(
                ReminderState.reference_type == reference_type,
                ReminderState.reference_id == reference_id,
                ReminderState.closed_at.is_(None),
            )
        )
    ).scalars()
    closed = 0
    for row in rows:
        row.closed_at = utcnow()
        closed += 1
    await db.flush()
    return closed


async def open_reminders(
    db: AsyncSession, *, event_key: str | None = None, open_only: bool = True
) -> list[ReminderState]:
    query = select(ReminderState).order_by(ReminderState.id.desc())
    if event_key:
        query = query.where(ReminderState.event_key == event_key)
    if open_only:
        query = query.where(ReminderState.closed_at.is_(None))
    return list((await db.execute(query)).scalars().all())


async def _apply_policy(
    db: AsyncSession,
    *,
    event_key: str,
    reference_type: str,
    reference_id: int,
    recipients: list[tuple[Identity | None, User | None]],
    context: dict[str, Any],
    link: str,
    policy: NotificationPolicy,
    now: datetime,
    escalation_recipients: list[User] | None = None,
    counter: dict[str, int],
) -> None:
    """Create or advance the reminder state of every recipient for one reference."""
    if not policy.enabled:
        return
    subject_template, intro_template = await template_for(db, event_key)
    # A policy's own subject/intro win over the template row when they differ from the default.
    if policy.subject and policy.subject != default_subject(event_key):
        subject_template = policy.subject
    if policy.intro_text and policy.intro_text != default_intro(event_key):
        intro_template = policy.intro_text
    targets: list[tuple[Identity | None, User | None]] = list(recipients)
    for user in escalation_recipients or []:
        targets.append((None, user))
    for recipient_identity, recipient_user in targets:
        user_id = recipient_user.id if recipient_user is not None else None
        state = None
        if user_id is not None:
            state = await db.scalar(
                select(ReminderState).where(
                    ReminderState.event_key == event_key,
                    ReminderState.reference_type == reference_type,
                    ReminderState.reference_id == reference_id,
                    ReminderState.recipient_user_id == user_id,
                )
            )
        occurrence = 1
        if state is not None and state.closed_at is None:
            if state.next_due_at > now:
                continue
            if policy.max_repeats is not None and state.occurrence >= policy.max_repeats:
                continue
            occurrence = state.occurrence + 1
        elif state is not None:
            continue
        dedupe_extra = f"occ{occurrence}"
        await _deliver(
            db,
            event_key=event_key,
            reference_type=reference_type,
            reference_id=reference_id,
            recipient_identity=recipient_identity,
            recipient_user=recipient_user,
            context={**context, "occurrence": occurrence},
            occurrence=occurrence,
            dedupe_extra=dedupe_extra,
            policy=policy,
            subject_template=subject_template,
            intro_template=intro_template,
            link=link,
        )
        counter["sent"] += 1
        if user_id is not None:
            if state is None:
                state = ReminderState(
                    event_key=event_key,
                    reference_type=reference_type,
                    reference_id=reference_id,
                    recipient_user_id=user_id,
                    first_sent_at=now,
                    last_sent_at=now,
                    occurrence=occurrence,
                    next_due_at=next_due(now, policy.repeat_every, policy.repeat_unit),
                )
                db.add(state)
            else:
                state.occurrence = occurrence
                state.last_sent_at = now
                state.next_due_at = next_due(now, policy.repeat_every, policy.repeat_unit)
            if (
                policy.escalate_after_repeats is not None
                and occurrence >= policy.escalate_after_repeats
                and state.escalated_at is None
            ):
                state.escalated_at = now
        if occurrence == 1 and user_id is None:
            # Mail-only recipients still get the initial notice; nothing to schedule without a
            # login to key the state on, so repeats are tracked only for users.
            continue
    await db.flush()


async def notification_scan(db: AsyncSession, *, now: datetime | None = None) -> dict[str, int]:
    """One scan over every active reference. Cheap when nothing is due.

    Returns counters: ``sent`` (notices/reminders queued), ``campaigns``, ``tasks``,
    ``overrides`` (references examined).
    """
    moment = now or utcnow()
    counter = {"sent": 0, "campaigns": 0, "tasks": 0, "overrides": 0, "escalations": 0}
    await ensure_seeded(db)
    await _scan_campaigns(db, moment, counter)
    await _scan_tasks(db, moment, counter)
    await _scan_overrides(db, moment, counter)
    await db.flush()
    return counter


async def _scan_campaigns(db: AsyncSession, now: datetime, counter: dict[str, int]) -> None:
    """Pending campaign items per (campaign, effective assignee)."""
    campaigns = (
        (await db.execute(select(Campaign).where(Campaign.status == "active"))).scalars().all()
    )
    if not campaigns:
        return
    rows = (
        await db.execute(
            select(
                CampaignItem.campaign_id,
                CampaignItem.identity_id,
                CampaignItem.assignee_identity_id,
                func.count(CampaignItem.id),
            )
            .where(
                CampaignItem.campaign_id.in_([campaign.id for campaign in campaigns]),
                CampaignItem.decision == "pending",
            )
            .group_by(
                CampaignItem.campaign_id,
                CampaignItem.identity_id,
                CampaignItem.assignee_identity_id,
            )
        )
    ).all()
    by_campaign: dict[int, list[Any]] = {}
    for row in rows:
        by_campaign.setdefault(int(row[0]), []).append(row)
    for campaign in campaigns:
        groups = by_campaign.get(campaign.id)
        if not groups:
            continue
        counter["campaigns"] += 1
        is_overdue = campaign.due_at is not None and campaign.due_at < now
        event_key = "certification_overdue" if is_overdue else "certification_review_pending"
        policy = await policy_for(db, event_key, campaign.reminder_policy)
        if not policy.enabled:
            continue
        pending_total = sum(int(row[3]) for row in groups)
        seen_assignees: set[int | None] = set()
        for _campaign_id, _identity_id, assignee_id, _count in groups:
            assignee = assignee_id or campaign.reviewer_identity_id
            if assignee in seen_assignees:
                continue
            seen_assignees.add(assignee)
            assignee_identity = await db.get(Identity, assignee) if assignee else None
            user = await user_for_identity(db, assignee)
            if assignee_identity is None and user is None:
                continue
            context = await _campaign_context(db, campaign, pending_total, event_key)
            await _apply_policy(
                db,
                event_key=event_key,
                reference_type="campaign",
                reference_id=campaign.id,
                recipients=[(assignee_identity, user)],
                context=context,
                link=action_link("campaign", campaign.id),
                policy=policy,
                now=now,
                counter=counter,
            )


async def _campaign_context(
    db: AsyncSession, campaign: Campaign, pending_total: int, event_key: str
) -> dict[str, Any]:
    return {
        "app_name": get_settings().app_name or "Simplified-IAM",
        "campaign_name": campaign.name,
        "campaign_id": campaign.id,
        "due_date": format_utc(campaign.due_at) if campaign.due_at else "—",
        "pending_count": pending_total,
        "event_label": EVENT_LABELS.get(event_key, event_key),
    }


async def _scan_tasks(db: AsyncSession, now: datetime, counter: dict[str, int]) -> None:
    """Open remediation tasks: the assignee (or the admins when unassigned)."""
    tasks = (
        (await db.execute(select(RemediationTask).where(RemediationTask.status == "open")))
        .scalars()
        .all()
    )
    if not tasks:
        return
    policy = await policy_for(db, "remediation_open")
    if not policy.enabled:
        return
    for task in tasks:
        counter["tasks"] += 1
        identity = await db.get(Identity, task.identity_id)
        assignee_identity = (
            await db.get(Identity, task.assignee_identity_id) if task.assignee_identity_id else None
        )
        user = await user_for_identity(db, task.assignee_identity_id)
        recipients: list[tuple[Identity | None, User | None]] = []
        escalation: list[User] = []
        if task.assignee_identity_id is None:
            escalation = await admins(db)
        elif user is not None or assignee_identity is not None:
            recipients.append((assignee_identity, user))
        entitlement_name = ""
        from app.models.entitlement import Entitlement

        entitlement = await db.get(Entitlement, task.entitlement_id)
        if entitlement is not None:
            entitlement_name = entitlement.name
        source_name = ""
        if task.source_id is not None:
            from app.models.source import DataSource

            source = await db.get(DataSource, task.source_id)
            if source is not None:
                source_name = source.name
        context = {
            "app_name": get_settings().app_name or "Simplified-IAM",
            "identity_name": (identity.display_name or identity.username) if identity else "",
            "item_name": entitlement_name,
            "source_name": source_name,
            "campaign_name": "",
            "due_date": "—",
            "pending_count": 1,
            "event_label": EVENT_LABELS["remediation_open"],
        }
        await _apply_policy(
            db,
            event_key="remediation_open",
            reference_type="remediation_task",
            reference_id=task.id,
            recipients=recipients,
            context=context,
            link=action_link("remediation_task", task.id),
            policy=policy,
            now=now,
            escalation_recipients=escalation,
            counter=counter,
        )


async def _scan_overrides(db: AsyncSession, now: datetime, counter: dict[str, int]) -> None:
    """Pending self-approval overrides: the administrators."""
    overrides = (
        (
            await db.execute(
                select(SelfApprovalOverride).where(SelfApprovalOverride.status == "pending")
            )
        ).scalars()
    ).all()
    if not overrides:
        return
    policy = await policy_for(db, "self_approval_override_pending")
    if not policy.enabled:
        return
    admins_list = await admins(db)
    if not admins_list:
        return
    for override in overrides:
        counter["overrides"] += 1
        identity = (
            await db.get(Identity, override.requested_for_identity_id)
            if override.requested_for_identity_id
            else None
        )
        context = {
            "app_name": get_settings().app_name or "Simplified-IAM",
            "identity_name": (identity.display_name or identity.username) if identity else "",
            "item_name": f"override #{override.id}",
            "source_name": "",
            "campaign_name": "",
            "due_date": "—",
            "pending_count": 1,
            "event_label": EVENT_LABELS["self_approval_override_pending"],
            "reason": override.reason,
        }
        await _apply_policy(
            db,
            event_key="self_approval_override_pending",
            reference_type="self_approval_override",
            reference_id=override.id,
            recipients=[(None, admin) for admin in admins_list],
            context=context,
            link=action_link("self_approval_override", override.id),
            policy=policy,
            now=now,
            counter=counter,
        )


async def notify_event(
    db: AsyncSession,
    *,
    event_key: str,
    reference_type: str,
    reference_id: int,
    recipient_identity: Identity | None,
    context: dict[str, Any],
    link: str,
    campaign_id: int | None = None,
    dedupe_extra: str | None = None,
    track: bool = True,
) -> list[NotifyResult]:
    """Send the **first** occurrence of an event now (reassignment, task opened, …).

    When ``track`` is set the reminder state is created so the scan continues the schedule.
    """
    policy = await policy_for(db, event_key)
    counter = {"sent": 0}
    subject_template, intro_template = await template_for(db, event_key)
    user = await user_for_identity(db, recipient_identity.id if recipient_identity else None)
    rendered = render_text(subject_template, intro_template, {**context, "occurrence": 1})
    results: list[NotifyResult] = []
    target = user or recipient_identity
    if target is not None:
        results.append(
            await notify(
                db,
                target,
                "policy_message",
                {
                    **context,
                    "intro": rendered.intro,
                    "subject": rendered.subject,
                    "link": link,
                    "occurrence": 1,
                },
                reference_type=reference_type,
                reference_id=reference_id,
                dedupe_extra=dedupe_extra or "occ1",
                respect_settings=False,
            )
        )
        counter["sent"] += 1
    if user is not None:
        await _in_app(
            db,
            user=user,
            kind=event_key,
            title=rendered.subject,
            body=rendered.intro,
            reference_type=reference_type,
            reference_id=reference_id,
            link=link,
        )
    if track and user is not None and policy.enabled:
        existing = await db.scalar(
            select(ReminderState).where(
                ReminderState.event_key == event_key,
                ReminderState.reference_type == reference_type,
                ReminderState.reference_id == reference_id,
                ReminderState.recipient_user_id == user.id,
            )
        )
        now = utcnow()
        if existing is None:
            db.add(
                ReminderState(
                    event_key=event_key,
                    reference_type=reference_type,
                    reference_id=reference_id,
                    recipient_user_id=user.id,
                    first_sent_at=now,
                    last_sent_at=now,
                    occurrence=1,
                    next_due_at=next_due(now, policy.repeat_every, policy.repeat_unit),
                )
            )
        elif existing.closed_at is not None:
            existing.closed_at = None
            existing.occurrence = 1
            existing.first_sent_at = now
            existing.last_sent_at = now
            existing.escalated_at = None
            existing.next_due_at = next_due(now, policy.repeat_every, policy.repeat_unit)
    await db.flush()
    return results


async def inbox(
    db: AsyncSession,
    *,
    user_id: int,
    unread_only: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    """The bell's inbox payload: items, total, unread."""
    query = select(Notification).where(Notification.user_id == user_id)
    count_query = (
        select(func.count()).select_from(Notification).where(Notification.user_id == user_id)
    )
    if unread_only:
        query = query.where(Notification.read_at.is_(None))
        count_query = count_query.where(Notification.read_at.is_(None))
    total = int(await db.scalar(count_query) or 0)
    rows = (
        (await db.execute(query.order_by(Notification.id.desc()).limit(limit).offset(offset)))
        .scalars()
        .all()
    )
    unread = int(
        await db.scalar(
            select(func.count())
            .select_from(Notification)
            .where(Notification.user_id == user_id, Notification.read_at.is_(None))
        )
        or 0
    )
    return {
        "items": [
            {
                "id": row.id,
                "kind": row.kind,
                "title": row.title,
                "body": row.body,
                "reference_type": row.reference_type,
                "reference_id": row.reference_id,
                "link": row.link,
                "created_at": row.created_at.isoformat() if row.created_at else None,
                "read_at": row.read_at.isoformat() if row.read_at else None,
            }
            for row in rows
        ],
        "total": total,
        "unread": unread,
    }


async def mark_read(db: AsyncSession, *, user_id: int, ids: list[int] | None) -> int:
    """Mark notifications read: the given ids, or every notification of the user."""
    query = select(Notification).where(Notification.user_id == user_id)
    if ids:
        query = query.where(Notification.id.in_(ids))
    rows = (await db.execute(query)).scalars().all()
    for row in rows:
        row.read_at = utcnow()
    await db.flush()
    return len(rows)
