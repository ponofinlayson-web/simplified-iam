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

import html
import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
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
from app.services.email.variables import ROLE_NAME_PLACEHOLDERS

logger = logging.getLogger("simplified-iam.policies")

PLACEHOLDERS = (
    "{app_name}",
    "{recipient_name}",
    "{identity_name}",
    "{username}",
    "{department}",
    "{item_name}",
    "{entitlement_name}",
    "{source_name}",
    "{campaign_name}",
    "{due_date}",
    "{occurrence}",
    "{link}",
    "{pending_count}",
    "{event_type}",
    "{starts_at}",
    "{expires_at}",
    # Role variables (Phase K)
    "{reviewer_name}",
    "{reviewer_email}",
    "{manager_name}",
    "{manager_email}",
    "{source_owner_name}",
    "{source_owner_email}",
    "{technician_name}",
    "{technician_email}",
    "{requester_name}",
    "{requester_email}",
    "{approver_names}",
    "{approver_emails}",
    "{decided_by}",
    "{assignee_name}",
    "{assignee_email}",
    # Stage variables (Phase P)
    "{stage_name}",
    # Structured variables
    "{sources}",
    "{entitlements_table}",
    # Counts
    "{total_count}",
    "{decided_count}",
    "{completion_percent}",
    "{open_campaign_count}",
)

EVENT_LABELS = {
    "certification_review_pending": "Certification review pending",
    "certification_overdue": "Certification overdue",
    "remediation_open": "Remediation task open",
    "reassignment": "Review reassigned",
    "self_approval_override_pending": "Self-approval override pending",
    "self_approval_override_decided": "Self-approval override decided",
    "access_request_approval_pending": "Access request approval pending",
    "access_request_fulfilment_pending": "Access request fulfilment pending",
    "remediation_detected": "Remediation: removal detected by sync",
    "remediation_still_present": "Remediation: access still present",
    # Access-request outcomes (one-off notices, Phase H run 2 — not reminder-tracked).
    "request_approved": "Access request approved",
    "request_rejected": "Access request rejected",
    "request_cancelled": "Access request cancelled",
    "request_fulfilled": "Access request fulfilled",
    # Time-bound access outcomes (Phase N — one-off notices, not reminder-tracked).
    "request_activated": "Access window started",
    "request_expired": "Access window ended",
    # Lifecycle event notifications (Phase L — sent by an automation rule's ``notify`` action).
    "lifecycle_event": "Identity lifecycle event",
    # Multi-stage campaigns (Phase P — one-off stage-ready notice).
    "campaign_stage_ready": "Campaign stage ready",
}

# The repeating reminder events that may be digested into one mail per recipient per interval.
DIGEST_EVENTS = (
    "certification_review_pending",
    "certification_overdue",
    "remediation_open",
    "access_request_approval_pending",
    "access_request_fulfilment_pending",
    "self_approval_override_pending",
)

PLACEHOLDER_HELP = {
    "{app_name}": "Application name",
    "{recipient_name}": "Who receives the message",
    "{identity_name}": "Person the item is about",
    "{username}": "The identity's username",
    "{department}": "The identity's department",
    "{item_name}": "Entitlement or task name",
    "{entitlement_name}": "The entitlement involved in the event",
    "{source_name}": "Source of the access",
    "{campaign_name}": "Campaign name",
    "{due_date}": "Due date, readable form",
    "{occurrence}": "Reminder number (1 = first)",
    "{link}": "Absolute link to the action",
    "{pending_count}": "Items still waiting",
    "{event_type}": "The lifecycle event type (joiner, mover, leaver, …)",
    "{starts_at}": "When the access window starts (readable form)",
    "{expires_at}": "When the access window ends (readable form)",
    "{reviewer_name}": "The campaign reviewer (name)",
    "{reviewer_email}": "The campaign reviewer (email)",
    "{manager_name}": "The person's manager (name)",
    "{manager_email}": "The person's manager (email)",
    "{source_owner_name}": "The source owner (name)",
    "{source_owner_email}": "The source owner (email)",
    "{technician_name}": "The source technician (name)",
    "{technician_email}": "The source technician (email)",
    "{requester_name}": "Who requested (name)",
    "{requester_email}": "Who requested (email)",
    "{approver_names}": "Pending approvers (names)",
    "{approver_emails}": "Pending approvers (emails)",
    "{decided_by}": "Who decided the item",
    "{assignee_name}": "Current assignee (name)",
    "{assignee_email}": "Current assignee (email)",
    "{stage_name}": "Review stage label (manager, entitlement owner, source owner)",
    "{sources}": "Sources in scope, comma-separated",
    "{entitlements_table}": "The entitlements in scope (a table in HTML)",
    "{total_count}": "Total items in scope",
    "{decided_count}": "Items already decided",
    "{completion_percent}": "Decision completion (0-100)",
    "{open_campaign_count}": "Open campaigns listed in a digest",
}


def label_for(event_key: str) -> str:
    """Readable label for a notification event, shared by the policy and template payloads."""
    return EVENT_LABELS.get(event_key, event_key.replace("_", " ").capitalize())


def placeholder_catalogue() -> list[tuple[str, str]]:
    """Every placeholder the renderer understands, in display order, with its help text."""
    return [(name, PLACEHOLDER_HELP.get(name, "")) for name in PLACEHOLDERS]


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


def _repeat_for(policy: NotificationPolicy, override: tuple[int, str] | None) -> tuple[int, str]:
    return override or (policy.repeat_every, policy.repeat_unit)


def profile_repeat(reminder_policy: dict[str, Any] | None) -> tuple[int, str] | None:
    """The (every, unit) a profile's reminder override names, when it names a valid one."""
    if not isinstance(reminder_policy, dict):
        return None
    every, unit = reminder_policy.get("repeat_every"), reminder_policy.get("repeat_unit")
    if isinstance(every, bool) or not isinstance(every, int) or every < 1:
        return None
    if unit not in ("minutes", "hours", "days", "weeks", "months"):
        return None
    return every, unit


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


def safe_format(template: str, context: dict[str, Any], medium: str = "text") -> str:
    """Render ``{placeholders}``; unknown placeholders become empty and never raise.

    ``medium="text"`` (the default) uses the plain-text value. ``medium="html"`` uses the
    ``{name}_html`` sibling when one exists and inserts it *unescaped* (template-generated,
    trusted HTML — e.g. ``entitlements_table_html``); every other value is HTML-escaped so
    operator text never injects markup. A ``*_name`` placeholder that resolves to ``None``
    renders "not set"; every other missing value stays empty.
    """
    values = dict(context)

    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if medium == "html":
            html_value = values.get(f"{name}_html")
            if html_value is not None:
                return str(html_value)
        value = values.get(name)
        if value is None:
            return "not set" if name in ROLE_NAME_PLACEHOLDERS else ""
        text = str(value)
        if medium == "html":
            text = html.escape(text, quote=True)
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
    """Create any missing policy/template rows and default automation rules (idempotent)."""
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
    from app.services.automation import seed_default_rules

    await seed_default_rules(db)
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
    intro_html: str


def render_text(
    subject_template: str, intro_template: str, context: dict[str, Any]
) -> RenderedText:
    """Render the subject and intro for a policy with a context.

    ``subject`` and ``intro`` are the plain-text renderings (the subject is never rich); the
    extra ``intro_html`` is the HTML rendering with structured variables inserted unescaped.
    """
    return RenderedText(
        subject=safe_format(subject_template, context, "text").strip() or "Notification",
        intro=safe_format(intro_template, context, "text").strip(),
        intro_html=safe_format(intro_template, context, "html").strip(),
    )


async def enrich_event_context(
    db: AsyncSession,
    *,
    reference_type: str,
    reference_id: int,
    base: dict[str, Any],
    campaign_id: int | None = None,
    assignee_identity_id: int | None = None,
) -> dict[str, Any]:
    """Merge the role/structured/count variables into a builder's base context."""
    from app.services.email.variables import build_event_context

    return await build_event_context(
        db,
        reference_type=reference_type,
        reference_id=reference_id,
        campaign_id=campaign_id,
        assignee_identity_id=assignee_identity_id,
        base=base,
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
    if reference_type == "access_request":
        # The recipient's / requester's view of their request.
        return f"{base}/my-requests/{reference_id}"
    if reference_type == "access_request_approval":
        # An approver acts on the Approvals page (the admin request page is admin/auditor only).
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


def recipient_name(recipient_identity: Identity | None, recipient_user: User | None) -> str:
    """The name a message greets: identity display name → username → user display name.

    Rendered per recipient, never taken from the event context (which describes the subject
    of the event, not who is being addressed). Empty when nothing is known; ``_deliver``
    substitutes a neutral fallback so no body ever says "Hello ,".
    """
    if recipient_identity is not None:
        return (
            (recipient_identity.display_name or "").strip()
            or (recipient_identity.username or "").strip()
            or (recipient_identity.email or "").strip()
            or ""
        )
    if recipient_user is not None:
        return (
            (getattr(recipient_user, "display_name", None) or "").strip()
            or (recipient_user.username or "").strip()
            or (recipient_user.email or "").strip()
            or ""
        )
    return ""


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
    repeat_override: tuple[int, str] | None = None,
) -> list[NotifyResult]:
    """One occurrence: in-app row (when the recipient has a login) + mail through the outbox.

    ``recipient_name`` is resolved here, per recipient, and overrides whatever the event
    context carried (the context describes the event's subject, not who is greeted).
    """
    results: list[NotifyResult] = []
    context = {
        **context,
        "recipient_name": recipient_name(recipient_identity, recipient_user) or "there",
    }
    rendered = render_text(subject_template, intro_template, context)
    subject = rendered.subject
    intro = rendered.intro
    intro_html = rendered.intro_html
    is_reminder = occurrence > 1
    if is_reminder:
        every, unit = repeat_override or (policy.repeat_every, policy.repeat_unit)
        interval = humanize_interval(every, unit)
        prefix = f"This is reminder {occurrence - 1} ({interval}). "
        subject = f"Reminder {occurrence - 1}: {subject}"
        intro = prefix + intro
        intro_html = html.escape(prefix) + intro_html
    body_context = {
        **context,
        "intro": intro,
        "intro_html": intro_html,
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


async def close_for_recipient(
    db: AsyncSession,
    *,
    event_key: str,
    reference_type: str,
    reference_id: int,
    user_id: int,
) -> int:
    """Stop the reminders addressed to one login for a reference (the approver decided)."""
    rows = (
        (
            await db.execute(
                select(ReminderState).where(
                    ReminderState.event_key == event_key,
                    ReminderState.reference_type == reference_type,
                    ReminderState.reference_id == reference_id,
                    ReminderState.recipient_user_id == user_id,
                    ReminderState.closed_at.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    for row in rows:
        row.closed_at = utcnow()
    await db.flush()
    return len(rows)


async def open_reminders(
    db: AsyncSession, *, event_key: str | None = None, open_only: bool = True
) -> list[ReminderState]:
    query = select(ReminderState).order_by(ReminderState.id.desc())
    if event_key:
        query = query.where(ReminderState.event_key == event_key)
    if open_only:
        query = query.where(ReminderState.closed_at.is_(None))
    return list((await db.execute(query)).scalars().all())


async def list_states(
    db: AsyncSession, *, event_key: str | None = None, open_only: bool = True
) -> dict[str, Any]:
    """Reminder states with their recipient, for the admin's "what is scheduled" view."""
    rows = await open_reminders(db, event_key=event_key, open_only=open_only)
    user_ids = {row.recipient_user_id for row in rows if row.recipient_user_id is not None}
    names: dict[int, str] = {}
    if user_ids:
        for user in (await db.execute(select(User).where(User.id.in_(user_ids)))).scalars():
            names[user.id] = user.username
    items = [
        {
            "id": row.id,
            "event_key": row.event_key,
            "reference_type": row.reference_type,
            "reference_id": row.reference_id,
            "recipient_user_id": row.recipient_user_id,
            "recipient_username": names.get(row.recipient_user_id or 0),
            "occurrence": row.occurrence,
            "first_sent_at": row.first_sent_at,
            "last_sent_at": row.last_sent_at,
            "next_due_at": row.next_due_at,
            "escalated_at": row.escalated_at,
            "closed_at": row.closed_at,
        }
        for row in rows
    ]
    return {"items": items, "total": len(items)}


async def _reminder_state(
    db: AsyncSession, *, event_key: str, reference_type: str, reference_id: int, user_id: int
) -> ReminderState | None:
    return await db.scalar(
        select(ReminderState).where(
            ReminderState.event_key == event_key,
            ReminderState.reference_type == reference_type,
            ReminderState.reference_id == reference_id,
            ReminderState.recipient_user_id == user_id,
        )
    )


def _naive_utc(moment: datetime) -> datetime:
    """Normalize any datetime to naive UTC (the columns are ``TIMESTAMP WITHOUT TIME ZONE``).

    SQLite stores datetimes without timezone info, so the app's DateTime columns are naive UTC
    everywhere; Postgres rejects an offset-aware value into such a column. Callers (including the
    reminder tests' frozen clocks) may pass an aware UTC datetime, so collapse it here.
    """
    if moment.tzinfo is None:
        return moment
    return moment.astimezone(UTC).replace(tzinfo=None)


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
    repeat_override: tuple[int, str] | None = None,
) -> None:
    """Create or advance the reminder state of every recipient for one reference.

    Each primary recipient has their own schedule: the first occurrence is sent at once, later
    ones only once ``next_due_at`` has passed and ``max_repeats`` has not been reached. When the
    occurrence of this round reaches ``escalate_after_repeats``, every administrator (who is not
    already a recipient) receives that occurrence too, once per occurrence. ``repeat_override``
    (every, unit) replaces the policy's interval for this reference (a profile's reminder setting).
    """
    if not policy.enabled:
        return
    now = _naive_utc(now)
    if policy.digest:
        # Digest-enabled events are delivered by ``_scan_digests`` as one mail per recipient per
        # interval; the per-reference reminder path is suppressed.
        return
    subject_template, intro_template = await template_for(db, event_key)
    # A policy's own subject/intro win over the template row when they differ from the default.
    if policy.subject and policy.subject != default_subject(event_key):
        subject_template = policy.subject
    if policy.intro_text and policy.intro_text != default_intro(event_key):
        intro_template = policy.intro_text
    targets: list[tuple[Identity | None, User | None]] = [
        *recipients,
        *((None, admin) for admin in escalation_recipients or []),
    ]
    # Phase K: a scoped rule overrides the template AND the policy, and adds extra recipients.
    from app.services.email import rules as email_rules

    scope = await email_rules.reference_scope(
        db, reference_type=reference_type, reference_id=reference_id
    )
    rule = await email_rules.rule_for(
        db,
        event_key,
        source_id=scope["source_id"],
        access_profile_id=scope["access_profile_id"],
        privileged=scope["privileged"],
    )
    if rule is not None:
        if rule.subject:
            subject_template = rule.subject
        if rule.intro_text:
            intro_template = rule.intro_text
        targets = [
            *targets,
            *await email_rules.resolve_extra_recipients(
                db, rule, reference_type=reference_type, reference_id=reference_id
            ),
        ]
    seen_users: set[int] = set()
    seen_identities: set[int] = set()
    round_occurrence = 0

    async def send(
        recipient_identity: Identity | None,
        recipient_user: User | None,
        occurrence: int,
        *,
        escalation: bool,
    ) -> None:
        await _deliver(
            db,
            event_key=event_key,
            reference_type=reference_type,
            reference_id=reference_id,
            recipient_identity=recipient_identity,
            recipient_user=recipient_user,
            context={**context, "occurrence": occurrence},
            occurrence=occurrence,
            dedupe_extra=f"occ{occurrence}",
            policy=policy,
            subject_template=subject_template,
            intro_template=intro_template,
            link=link,
            repeat_override=repeat_override,
        )
        counter["sent"] += 1
        if escalation:
            counter["escalations"] += 1
        if recipient_user is None:
            return
        state = await _reminder_state(
            db,
            event_key=event_key,
            reference_type=reference_type,
            reference_id=reference_id,
            user_id=recipient_user.id,
        )
        if state is None:
            state = ReminderState(
                event_key=event_key,
                reference_type=reference_type,
                reference_id=reference_id,
                recipient_user_id=recipient_user.id,
                first_sent_at=now,
                occurrence=occurrence,
            )
            db.add(state)
        elif state.closed_at is not None:
            state.closed_at = None
            state.first_sent_at = now
            state.escalated_at = None
        state.occurrence = occurrence
        state.last_sent_at = now
        every, unit = repeat_override or (policy.repeat_every, policy.repeat_unit)
        state.next_due_at = next_due(now, every, unit)
        if policy.escalate_after_repeats is not None and occurrence >= int(
            policy.escalate_after_repeats
        ):
            state.escalated_at = state.escalated_at or now

    for recipient_identity, recipient_user in targets:
        user_id = recipient_user.id if recipient_user is not None else None
        identity_id = recipient_identity.id if recipient_identity is not None else None
        if user_id is not None and user_id in seen_users:
            continue
        if identity_id is not None and identity_id in seen_identities:
            continue
        if user_id is not None:
            seen_users.add(user_id)
        if identity_id is not None:
            seen_identities.add(identity_id)
        if user_id is not None:
            state = await _reminder_state(
                db,
                event_key=event_key,
                reference_type=reference_type,
                reference_id=reference_id,
                user_id=user_id,
            )
            if state is not None and state.closed_at is None:
                if state.next_due_at > now:
                    continue
                if policy.max_repeats is not None and state.occurrence >= int(policy.max_repeats):
                    continue
                if int(context.get("pending_count", 1)) <= int(policy.repeat_while_pending_gt or 0):
                    # Nothing (more than N) is pending: stop repeating this reference. The state
                    # stays open so a later rise above N resumes the cadence.
                    continue
                occurrence = state.occurrence + 1
            elif state is not None:
                continue
            else:
                occurrence = 1
        else:
            occurrence = 1
        await send(recipient_identity, recipient_user, occurrence, escalation=False)
        round_occurrence = max(round_occurrence, occurrence)

    escalate_at = policy.escalate_after_repeats
    if escalate_at is not None and round_occurrence >= int(escalate_at):
        for admin in await admins(db):
            if admin.id in seen_users:
                continue
            seen_users.add(admin.id)
            admin_state = await _reminder_state(
                db,
                event_key=event_key,
                reference_type=reference_type,
                reference_id=reference_id,
                user_id=admin.id,
            )
            if (
                admin_state is not None
                and admin_state.closed_at is None
                and admin_state.occurrence >= round_occurrence
            ):
                continue
            await send(None, admin, round_occurrence, escalation=True)
    await db.flush()


async def notification_scan(db: AsyncSession, *, now: datetime | None = None) -> dict[str, int]:
    """One scan over every active reference. Cheap when nothing is due.

    Returns counters: ``sent`` (notices/reminders queued), ``campaigns``, ``tasks``,
    ``overrides`` (references examined).
    """
    moment = _naive_utc(now or utcnow())
    counter = {
        "sent": 0,
        "campaigns": 0,
        "tasks": 0,
        "overrides": 0,
        "escalations": 0,
        "requests": 0,
    }
    await ensure_seeded(db)
    await _scan_campaigns(db, moment, counter)
    await _scan_tasks(db, moment, counter)
    await _scan_requests(db, moment, counter)
    await _scan_overrides(db, moment, counter)
    await _scan_digests(db, moment, counter)
    await db.flush()
    return counter


async def scan_campaign(
    db: AsyncSession, campaign: Campaign, *, now: datetime, counter: dict[str, int]
) -> None:
    """Apply the review-pending / overdue policy for one active campaign, per effective assignee."""
    rows = (
        await db.execute(
            select(
                CampaignItem.identity_id,
                CampaignItem.assignee_identity_id,
                func.count(CampaignItem.id),
            )
            .where(CampaignItem.campaign_id == campaign.id, CampaignItem.decision == "pending")
            .group_by(CampaignItem.identity_id, CampaignItem.assignee_identity_id)
        )
    ).all()
    if not rows:
        return
    counter["campaigns"] += 1
    is_overdue = campaign.due_at is not None and campaign.due_at < now
    event_key = "certification_overdue" if is_overdue else "certification_review_pending"
    policy = await policy_for(db, event_key, campaign.reminder_policy)
    if not policy.enabled:
        return
    pending_total = sum(int(row[2]) for row in rows)
    seen_assignees: set[int | None] = set()
    for _identity_id, assignee_id, _count in rows:
        assignee = assignee_id or campaign.reviewer_identity_id
        if assignee in seen_assignees:
            continue
        seen_assignees.add(assignee)
        assignee_identity = await db.get(Identity, assignee) if assignee else None
        user = await user_for_identity(db, assignee)
        if assignee_identity is None and user is None:
            continue
        context = await _campaign_context(
            db, campaign, pending_total, event_key, assignee_identity_id=assignee
        )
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


async def _scan_campaigns(db: AsyncSession, now: datetime, counter: dict[str, int]) -> None:
    """Pending campaign items per (campaign, effective assignee).

    Campaign states are closed once the campaign is no longer active or nothing is pending.
    """
    campaigns = (await db.execute(select(Campaign))).scalars().all()
    for campaign in campaigns:
        if campaign.status != "active":
            await _close_campaign_states(db, campaign, counter)
            continue
        pending = await db.scalar(
            select(func.count(CampaignItem.id)).where(
                CampaignItem.campaign_id == campaign.id, CampaignItem.decision == "pending"
            )
        )
        if not pending:
            await _close_campaign_states(db, campaign, counter)
            continue
        await scan_campaign(db, campaign, now=now, counter=counter)


async def _close_campaign_states(
    db: AsyncSession, campaign: Campaign, counter: dict[str, int]
) -> None:
    closed = await close_all_for_reference(db, reference_type="campaign", reference_id=campaign.id)
    if closed:
        counter["closed"] = counter.get("closed", 0) + closed


async def _campaign_context(
    db: AsyncSession,
    campaign: Campaign,
    pending_total: int,
    event_key: str,
    *,
    assignee_identity_id: int | None = None,
) -> dict[str, Any]:
    base = {
        "app_name": get_settings().app_name or "Simplified-IAM",
        "campaign_name": campaign.name,
        "campaign_id": campaign.id,
        "due_date": format_utc(campaign.due_at) if campaign.due_at else "—",
        "pending_count": pending_total,
        "event_label": EVENT_LABELS.get(event_key, event_key),
        "recipient_name": await identity_name(db, assignee_identity_id),
        "identity_name": await identity_name(db, assignee_identity_id),
    }
    return await enrich_event_context(
        db,
        reference_type="campaign",
        reference_id=campaign.id,
        assignee_identity_id=assignee_identity_id,
        base=base,
    )


async def _scan_tasks(db: AsyncSession, now: datetime, counter: dict[str, int]) -> None:
    """Open remediation tasks: the assignee (or the admins when unassigned).

    Grant tasks of access requests are covered by ``_scan_requests`` with their own policy."""
    tasks = (
        (
            await db.execute(
                select(RemediationTask).where(
                    RemediationTask.status == "open", RemediationTask.kind != "grant"
                )
            )
        )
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
        base = {
            "app_name": get_settings().app_name or "Simplified-IAM",
            "identity_name": (identity.display_name or identity.username) if identity else "",
            "item_name": entitlement_name,
            "source_name": source_name,
            "campaign_name": "",
            "due_date": "—",
            "pending_count": 1,
            "event_label": EVENT_LABELS["remediation_open"],
            "recipient_name": (assignee_identity.display_name or assignee_identity.username)
            if assignee_identity
            else "",
        }
        context = await enrich_event_context(
            db,
            reference_type="remediation_task",
            reference_id=task.id,
            base=base,
        )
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


async def _scan_requests(db: AsyncSession, now: datetime, counter: dict[str, int]) -> None:
    """Open access requests: every approver with a pending row (``access_request_approval_pending``)
    and the technician (or the admins) of an approved request's open grant task
    (``access_request_fulfilment_pending``). Locked rows and administrator fallbacks are skipped
    here: the override scan and the fallback's own first notice cover them."""
    from app.models.requests import AccessRequest, AccessRequestApproval

    requests = (
        (
            await db.execute(
                select(AccessRequest).where(
                    AccessRequest.status.in_(("pending", "pending_override", "approved"))
                )
            )
        )
        .scalars()
        .all()
    )
    if not requests:
        return
    approval_policy = await policy_for(db, "access_request_approval_pending")
    fulfilment_policy = await policy_for(db, "access_request_fulfilment_pending")
    from app.models.access_profile import AccessProfile

    profiles = {
        profile.id: profile
        for profile in (
            await db.execute(
                select(AccessProfile).where(
                    AccessProfile.id.in_({r.access_profile_id for r in requests})
                )
            )
        ).scalars()
    }
    for request in requests:
        counter["requests"] += 1
        identity = await db.get(Identity, request.identity_id)
        context = await _request_context(db, request, identity)
        profile = profiles.get(request.access_profile_id)
        repeat = profile_repeat(profile.reminder_policy if profile else None)
        if request.status in ("pending", "pending_override") and approval_policy.enabled:
            rows = (
                (
                    await db.execute(
                        select(AccessRequestApproval).where(
                            AccessRequestApproval.request_id == request.id,
                            AccessRequestApproval.status == "pending",
                        )
                    )
                )
                .scalars()
                .all()
            )
            recipients: list[tuple[Identity | None, User | None]] = []
            for row in rows:
                if row.assignee_identity_id is None:
                    continue
                approver = await db.get(Identity, row.assignee_identity_id)
                recipients.append((approver, await user_for_identity(db, row.assignee_identity_id)))
            if recipients:
                await _apply_policy(
                    db,
                    event_key="access_request_approval_pending",
                    reference_type="access_request",
                    reference_id=request.id,
                    recipients=recipients,
                    context=context,
                    link=action_link("access_request_approval", request.id),
                    policy=approval_policy,
                    now=now,
                    counter=counter,
                    repeat_override=repeat,
                )
        if (
            request.status == "approved"
            and request.fulfilment_task_id
            and fulfilment_policy.enabled
        ):
            task = await db.get(RemediationTask, request.fulfilment_task_id)
            if task is None or task.status != "open":
                continue
            recipients = []
            escalation: list[User] = []
            if task.assignee_identity_id is None:
                escalation = await admins(db)
            else:
                recipients.append(
                    (
                        await db.get(Identity, task.assignee_identity_id),
                        await user_for_identity(db, task.assignee_identity_id),
                    )
                )
            await _apply_policy(
                db,
                event_key="access_request_fulfilment_pending",
                reference_type="remediation_task",
                reference_id=task.id,
                recipients=recipients,
                context=context,
                link=action_link("remediation_task", task.id),
                policy=fulfilment_policy,
                now=now,
                escalation_recipients=escalation,
                counter=counter,
                repeat_override=repeat,
            )


async def _request_context(
    db: AsyncSession, request: Any, identity: Identity | None
) -> dict[str, Any]:
    from app.models.access_profile import AccessProfile

    profile = await db.get(AccessProfile, request.access_profile_id)
    source_name = ""
    if request.source_id is not None:
        from app.models.source import DataSource

        source = await db.get(DataSource, request.source_id)
        source_name = source.name if source else ""
    return await enrich_event_context(
        db,
        reference_type="access_request",
        reference_id=request.id,
        base={
            "app_name": get_settings().app_name or "Simplified-IAM",
            "identity_name": (identity.display_name or identity.username) if identity else "",
            "item_name": profile.name if profile else "",
            "source_name": source_name,
            "campaign_name": "",
            "due_date": "—",
            "pending_count": 1,
            "event_label": EVENT_LABELS["access_request_approval_pending"],
            "reason": request.justification or "",
        },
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
        context = await enrich_event_context(
            db,
            reference_type="self_approval_override",
            reference_id=override.id,
            base={
                "app_name": get_settings().app_name or "Simplified-IAM",
                "identity_name": (identity.display_name or identity.username) if identity else "",
                "item_name": f"override #{override.id}",
                "source_name": "",
                "campaign_name": "",
                "due_date": "—",
                "pending_count": 1,
                "event_label": EVENT_LABELS["self_approval_override_pending"],
                "reason": override.reason,
            },
        )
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


def _digest_recipient_key(identity: Identity | None, user: User | None) -> tuple[str, int]:
    if user is not None:
        return ("user", user.id)
    if identity is not None:
        return ("identity", identity.id)
    return ("none", 0)


async def _collect_digest_items(
    db: AsyncSession, event_key: str
) -> list[tuple[Identity | None, User | None, dict[str, str]]]:
    """Every open reference of one digest event as (recipient, item) triples.

    The item dict carries ``title`` / ``detail`` / ``link`` (the digest list rows) plus the
    aggregate summary keys ``identity_name`` / ``source_name`` / ``due``. Each reference also
    folds in its scoped rule's extra recipients (resolved by ``resolve_extra_recipients``).
    """
    from app.models.access_profile import AccessProfile
    from app.models.entitlement import Entitlement
    from app.models.requests import AccessRequest, AccessRequestApproval
    from app.models.source import DataSource

    out: list[tuple[Identity | None, User | None, dict[str, str]]] = []

    if event_key in ("certification_review_pending", "certification_overdue"):
        campaigns = (
            (await db.execute(select(Campaign).where(Campaign.status == "active"))).scalars().all()
        )
        for campaign in campaigns:
            rows = (
                await db.execute(
                    select(
                        CampaignItem.identity_id,
                        CampaignItem.assignee_identity_id,
                        func.count(CampaignItem.id),
                    )
                    .where(
                        CampaignItem.campaign_id == campaign.id,
                        CampaignItem.decision == "pending",
                    )
                    .group_by(CampaignItem.identity_id, CampaignItem.assignee_identity_id)
                )
            ).all()
            if not rows:
                continue
            overdue = campaign.due_at is not None and campaign.due_at < utcnow()
            if event_key == "certification_overdue" and not overdue:
                continue
            if event_key == "certification_review_pending" and overdue:
                continue
            pending_total = sum(int(row[2]) for row in rows)
            due = format_utc(campaign.due_at) if campaign.due_at else "—"
            seen: set[int | None] = set()
            for _identity_id, assignee_id, _count in rows:
                assignee = assignee_id or campaign.reviewer_identity_id
                if assignee in seen:
                    continue
                seen.add(assignee)
                identity = await db.get(Identity, assignee) if assignee else None
                user = await user_for_identity(db, assignee)
                if identity is None and user is None:
                    continue
                item = {
                    "title": campaign.name,
                    "detail": f"{pending_total} item(s) · Due {due}",
                    "link": action_link("campaign", campaign.id),
                    "identity_name": "",
                    "source_name": "",
                    "due": due,
                }
                out.append((identity, user, item))
                out.extend(await _digest_extra(db, event_key, "campaign", campaign.id, item))
        return out

    if event_key == "remediation_open":
        tasks = (
            (
                await db.execute(
                    select(RemediationTask).where(
                        RemediationTask.status == "open", RemediationTask.kind != "grant"
                    )
                )
            )
            .scalars()
            .all()
        )
        for task in tasks:
            identity = await db.get(Identity, task.identity_id)
            entitlement = await db.get(Entitlement, task.entitlement_id)
            item_name = entitlement.name if entitlement else "access"
            identity_label = (identity.display_name or identity.username) if identity else ""
            source_name = ""
            if task.source_id is not None:
                source = await db.get(DataSource, task.source_id)
                if source is not None:
                    source_name = source.name
            item = {
                "title": f"Remove {item_name} from {identity_label}",
                "detail": source_name,
                "link": action_link("remediation_task", task.id),
                "identity_name": identity_label,
                "source_name": source_name,
                "due": "—",
            }
            if task.assignee_identity_id is None:
                for admin in await admins(db):
                    out.append((None, admin, item))
            else:
                assignee = await db.get(Identity, task.assignee_identity_id)
                user = await user_for_identity(db, task.assignee_identity_id)
                if assignee is None and user is None:
                    continue
                out.append((assignee, user, item))
            out.extend(await _digest_extra(db, event_key, "remediation_task", task.id, item))
        return out

    if event_key == "access_request_approval_pending":
        requests = (
            (
                await db.execute(
                    select(AccessRequest).where(
                        AccessRequest.status.in_(("pending", "pending_override"))
                    )
                )
            )
            .scalars()
            .all()
        )
        profiles = (
            {
                profile.id: profile
                for profile in (
                    await db.execute(
                        select(AccessProfile).where(
                            AccessProfile.id.in_({r.access_profile_id for r in requests})
                        )
                    )
                ).scalars()
            }
            if requests
            else {}
        )
        for request in requests:
            identity = await db.get(Identity, request.identity_id)
            identity_label = (identity.display_name or identity.username) if identity else ""
            profile = profiles.get(request.access_profile_id)
            profile_name = profile.name if profile else "access"
            rows = (
                (
                    await db.execute(
                        select(AccessRequestApproval).where(
                            AccessRequestApproval.request_id == request.id,
                            AccessRequestApproval.status == "pending",
                        )
                    )
                )
                .scalars()
                .all()
            )
            approver_names = []
            for row in rows:
                if row.assignee_identity_id is None:
                    continue
                approver = await db.get(Identity, row.assignee_identity_id)
                if approver is not None:
                    approver_names.append(approver.display_name or approver.username)
            detail = (
                f"Approvers: {', '.join(approver_names)}" if approver_names else "Approvers pending"
            )
            for row in rows:
                if row.assignee_identity_id is None:
                    continue
                approver = await db.get(Identity, row.assignee_identity_id)
                user = await user_for_identity(db, row.assignee_identity_id)
                if approver is None and user is None:
                    continue
                item = {
                    "title": f"{identity_label} — {profile_name}",
                    "detail": detail,
                    "link": action_link("access_request_approval", request.id),
                    "identity_name": identity_label,
                    "source_name": profile_name,
                    "due": "—",
                }
                out.append((approver, user, item))
                out.extend(await _digest_extra(db, event_key, "access_request", request.id, item))
        return out

    if event_key == "access_request_fulfilment_pending":
        requests = (
            (
                await db.execute(
                    select(AccessRequest).where(
                        AccessRequest.status == "approved",
                        AccessRequest.fulfilment_task_id.isnot(None),
                    )
                )
            )
            .scalars()
            .all()
        )
        profiles = (
            {
                profile.id: profile
                for profile in (
                    await db.execute(
                        select(AccessProfile).where(
                            AccessProfile.id.in_({r.access_profile_id for r in requests})
                        )
                    )
                ).scalars()
            }
            if requests
            else {}
        )
        for request in requests:
            task = await db.get(RemediationTask, request.fulfilment_task_id)
            if task is None or task.status != "open":
                continue
            identity = await db.get(Identity, request.identity_id)
            identity_label = (identity.display_name or identity.username) if identity else ""
            profile = profiles.get(request.access_profile_id)
            profile_name = profile.name if profile else "access"
            source_name = ""
            if task.source_id is not None:
                source = await db.get(DataSource, task.source_id)
                if source is not None:
                    source_name = source.name
            item = {
                "title": f"{identity_label} — {profile_name}",
                "detail": source_name,
                "link": action_link("remediation_task", task.id),
                "identity_name": identity_label,
                "source_name": source_name,
                "due": "—",
            }
            if task.assignee_identity_id is None:
                for admin in await admins(db):
                    out.append((None, admin, item))
            else:
                assignee = await db.get(Identity, task.assignee_identity_id)
                user = await user_for_identity(db, task.assignee_identity_id)
                if assignee is None and user is None:
                    continue
                out.append((assignee, user, item))
            out.extend(await _digest_extra(db, event_key, "remediation_task", task.id, item))
        return out

    # self_approval_override_pending: the administrators.
    overrides = (
        (
            await db.execute(
                select(SelfApprovalOverride).where(SelfApprovalOverride.status == "pending")
            )
        )
        .scalars()
        .all()
    )
    admin_list = await admins(db)
    for override in overrides:
        identity = (
            await db.get(Identity, override.requested_for_identity_id)
            if override.requested_for_identity_id
            else None
        )
        identity_label = (identity.display_name or identity.username) if identity else ""
        item = {
            "title": f"Override #{override.id} — {identity_label}",
            "detail": "Self-approval override",
            "link": action_link("self_approval_override", override.id),
            "identity_name": identity_label,
            "source_name": "",
            "due": "—",
        }
        for admin in admin_list:
            out.append((None, admin, item))
        out.extend(await _digest_extra(db, event_key, "self_approval_override", override.id, item))
    return out


async def _digest_extra(
    db: AsyncSession,
    event_key: str,
    reference_type: str,
    reference_id: int,
    item: dict[str, str],
) -> list[tuple[Identity | None, User | None, dict[str, str]]]:
    """The rule extra-recipients for one reference (digest recipients, not subject overrides)."""
    from app.services.email import rules as email_rules

    scope = await email_rules.reference_scope(
        db, reference_type=reference_type, reference_id=reference_id
    )
    rule = await email_rules.rule_for(
        db,
        event_key,
        source_id=scope["source_id"],
        access_profile_id=scope["access_profile_id"],
        privileged=scope["privileged"],
    )
    if rule is None:
        return []
    extras = await email_rules.resolve_extra_recipients(
        db, rule, reference_type=reference_type, reference_id=reference_id
    )
    return [(identity, user, item) for identity, user in extras]


async def _close_stale_digest_states(
    db: AsyncSession, event_key: str, active_user_ids: set[int]
) -> None:
    """Close a digest sentinel state once a recipient has no open items for the event."""
    states = (
        (
            await db.execute(
                select(ReminderState).where(
                    ReminderState.event_key == event_key,
                    ReminderState.reference_type == "digest",
                    ReminderState.reference_id == 0,
                    ReminderState.closed_at.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    for state in states:
        if state.recipient_user_id not in active_user_ids:
            state.closed_at = utcnow()


async def _scan_digests(db: AsyncSession, now: datetime, counter: dict[str, int]) -> None:
    """One digest mail per recipient per interval for each digest-enabled repeating event."""
    for event_key in DIGEST_EVENTS:
        policy = await policy_for(db, event_key)
        if not policy.enabled or not policy.digest:
            continue
        items = await _collect_digest_items(db, event_key)
        subject_template, intro_template = await template_for(db, event_key)
        if policy.subject and policy.subject != default_subject(event_key):
            subject_template = policy.subject
        if policy.intro_text and policy.intro_text != default_intro(event_key):
            intro_template = policy.intro_text

        grouped: dict[
            tuple[str, int], tuple[Identity | None, User | None, list[dict[str, str]]]
        ] = {}
        for identity, user, item in items:
            key = _digest_recipient_key(identity, user)
            if key not in grouped:
                grouped[key] = (identity, user, [])
            grouped[key][2].append(item)

        await _close_stale_digest_states(
            db, event_key, {key[1] for key, value in grouped.items() if value[1] is not None}
        )

        for identity, user, item_list in grouped.values():
            n = len(item_list)
            if n <= int(policy.repeat_while_pending_gt or 0):
                continue
            # Identity-only recipients (no local login) still receive the digest once via
            # dedupe; only logged-in users get a reminder state, so they repeat per interval.
            recipient = user or identity
            state = None
            occurrence = 1
            if user is not None:
                state = await _reminder_state(
                    db,
                    event_key=event_key,
                    reference_type="digest",
                    reference_id=0,
                    user_id=user.id,
                )
                if state is not None and state.closed_at is None:
                    if state.next_due_at > now:
                        continue
                    if policy.max_repeats is not None and state.occurrence >= int(
                        policy.max_repeats
                    ):
                        continue
                    occurrence = state.occurrence + 1
                elif state is not None:
                    continue
            open_campaign_count = (
                n if event_key in ("certification_review_pending", "certification_overdue") else 0
            )
            ctx = {
                "app_name": get_settings().app_name or "Simplified-IAM",
                "recipient_name": recipient_name(identity, user) or "there",
                "event_label": EVENT_LABELS.get(event_key, event_key),
                "campaign_name": item_list[0]["title"] if n == 1 else f"{n} campaigns",
                "identity_name": (
                    item_list[0].get("identity_name", "") if n == 1 else f"{n} identities"
                ),
                "item_name": item_list[0]["title"] if n == 1 else f"{n} items",
                "source_name": (item_list[0].get("source_name", "") if n == 1 else f"{n} sources"),
                "due_date": item_list[0].get("due", "—"),
                "pending_count": n,
                "open_campaign_count": open_campaign_count,
            }
            rendered = render_text(subject_template, intro_template, ctx)
            await notify(
                db,
                recipient,
                "digest",
                {
                    **ctx,
                    "subject": rendered.subject,
                    "intro": rendered.intro,
                    "intro_html": rendered.intro_html,
                    "items": item_list,
                    "link": item_list[0]["link"],
                    "occurrence": occurrence,
                },
                reference_type="digest",
                reference_id=0,
                dedupe_extra=f"occ{occurrence}",
                respect_settings=False,
            )
            counter["sent"] += 1
            if user is None:
                continue
            now_ts = utcnow()
            if state is None:
                state = ReminderState(
                    event_key=event_key,
                    reference_type="digest",
                    reference_id=0,
                    recipient_user_id=user.id,
                    first_sent_at=now_ts,
                    occurrence=occurrence,
                )
                db.add(state)
            elif state.closed_at is not None:
                state.closed_at = None
                state.first_sent_at = now_ts
                state.escalated_at = None
            state.occurrence = occurrence
            state.last_sent_at = now_ts
            state.next_due_at = next_due(now_ts, policy.repeat_every, policy.repeat_unit)
    await db.flush()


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
    recipient_user: User | None = None,
    repeat_override: tuple[int, str] | None = None,
) -> list[NotifyResult]:
    """Send the **first** occurrence of an event now (reassignment, task opened, …).

    When ``track`` is set the reminder state is created so the scan continues the schedule.
    ``recipient_user`` addresses a login directly (an administrator fallback) instead of
    resolving the user from ``recipient_identity``.
    """
    policy = await policy_for(db, event_key)
    counter = {"sent": 0}
    subject_template, intro_template = await template_for(db, event_key)
    # Enrich the caller's context with the role/structured/count variables of this reference.
    context = await enrich_event_context(
        db,
        reference_type=reference_type,
        reference_id=reference_id,
        campaign_id=campaign_id,
        base=context,
    )
    # Phase K: a scoped rule overrides the template (and policy) and adds extra recipients.
    from app.services.email import rules as email_rules

    scope = await email_rules.reference_scope(
        db, reference_type=reference_type, reference_id=reference_id
    )
    rule = await email_rules.rule_for(
        db,
        event_key,
        source_id=scope["source_id"],
        access_profile_id=scope["access_profile_id"],
        privileged=scope["privileged"],
    )
    if rule is not None:
        if rule.subject:
            subject_template = rule.subject
        if rule.intro_text:
            intro_template = rule.intro_text

    primary_user = recipient_user or await user_for_identity(
        db, recipient_identity.id if recipient_identity else None
    )
    targets: list[tuple[Identity | None, User | None, str]] = [
        (recipient_identity, primary_user, dedupe_extra or "occ1")
    ]
    if rule is not None:
        targets.extend(
            (identity, user, "extra")
            for identity, user in await email_rules.resolve_extra_recipients(
                db, rule, reference_type=reference_type, reference_id=reference_id
            )
        )

    results: list[NotifyResult] = []
    seen_users: set[int] = set()
    seen_identities: set[int] = set()
    for identity, user, dedupe_key in targets:
        if user is not None and user.id in seen_users:
            continue
        if identity is not None and identity.id in seen_identities:
            continue
        if user is not None:
            seen_users.add(user.id)
        if identity is not None:
            seen_identities.add(identity.id)
        # The greeting is rendered per recipient: the event context describes the subject of the
        # event, never who is greeted (no "Hello ," first occurrence).
        rendered = render_text(
            subject_template,
            intro_template,
            {
                **context,
                "occurrence": 1,
                "recipient_name": recipient_name(identity, user) or "there",
            },
        )
        target = user or identity
        if target is not None:
            results.append(
                await notify(
                    db,
                    target,
                    "policy_message",
                    {
                        **context,
                        "intro": rendered.intro,
                        "intro_html": rendered.intro_html,
                        "subject": rendered.subject,
                        "link": link,
                        "occurrence": 1,
                    },
                    reference_type=reference_type,
                    reference_id=reference_id,
                    dedupe_extra=dedupe_key,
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
                        next_due_at=next_due(now, *_repeat_for(policy, repeat_override)),
                    )
                )
            elif existing.closed_at is not None:
                existing.closed_at = None
                existing.occurrence = 1
                existing.first_sent_at = now
                existing.last_sent_at = now
                existing.escalated_at = None
                existing.next_due_at = next_due(now, *_repeat_for(policy, repeat_override))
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
