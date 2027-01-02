"""Durable outbox: ``notify()`` queues, ``pump()`` delivers with backoff and a CAS claim.

Delivery rules the tests pin down:

- ``notify`` inserts one ``pending`` row, or a ``skipped`` row with a ``skip_reason`` when the
  recipient has no usable address — the log stays honest instead of silently dropping mail.
  Skipped rows carry the dedupe key too, so a periodic sweep that repeats the same event
  gets ``duplicate=True`` instead of adding one skipped row per tick.
- **Dedupe**: ``dedupe_key`` is unique. A reminder is keyed by ``(campaign, recipient, template,
  reminder_day)`` so a second scheduler tick queues nothing new.
- **Claim**: ``UPDATE ... WHERE status='pending'`` flips a row to ``sending`` before it leaves
  the queue, so two workers can never send the same row twice.
- **Backoff**: 1, 5, 15, 60, 240 minutes, then ``failed`` after 6 attempts. ``dev_sink`` marks
  the row ``skipped`` with ``skip_reason=dev_sink`` rather than pretending it was sent.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.email import EmailMessage
from app.models.mixins import utcnow
from app.services.email import sender
from app.services.email.settings_service import ResolvedEmailConfig, new_message_id
from app.services.email.templates import render

logger = logging.getLogger("simplified-iam.email.outbox")

BACKOFF_MINUTES = (1, 5, 15, 60, 240)
MAX_ATTEMPTS = 6
PUMP_LIMIT = 50

SKIP_NO_RECIPIENT = "no_recipient_email"
SKIP_DEV_SINK = "dev_sink"
SKIP_DISABLED = "email_disabled"
SKIP_INVALID_RECIPIENT = "invalid_recipient"


class NotifyResult:
    """Outcome of a ``notify()`` call: the row (or None when deduplicated)."""

    def __init__(self, row: EmailMessage | None, *, duplicate: bool = False) -> None:
        self.row = row
        self.duplicate = duplicate

    @property
    def skipped(self) -> bool:
        return bool(self.row is not None and self.row.status == "skipped")


def _normalize_recipient(recipient: Any) -> tuple[str | None, dict[str, Any]]:
    """Return ``(address, identity_context)`` for a user, an identity or a raw address."""
    if isinstance(recipient, str):
        return (recipient.strip() or None), {}
    email = getattr(recipient, "email", None)
    attributes = getattr(recipient, "attributes", None) or {}
    if not email:
        # Identity attributes may carry a mail address under a conventional key.
        for key in ("email", "mail", "email_address"):
            value = attributes.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip(), {}
    display = getattr(recipient, "display_name", None) or getattr(recipient, "username", None)
    return (email.strip() if isinstance(email, str) else None), {"recipient_name": display}


def _valid_address(address: str | None) -> bool:
    if not address or "@" not in address:
        return False
    local, _, domain = address.rpartition("@")
    return bool(local and domain and "." in domain)


async def resolve_recipient(db: AsyncSession, recipient: Any) -> str | None:
    """Resolve a user / identity / address to a deliverable email address."""
    if isinstance(recipient, str):
        return recipient.strip() or None
    email = getattr(recipient, "email", None)
    if email:
        return str(email).strip()
    identity_id = getattr(recipient, "identity_id", None)
    if identity_id is None:
        attributes = getattr(recipient, "attributes", None) or {}
        for key in ("email", "mail", "email_address"):
            value = attributes.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        return None
    from app.models.identity import Identity

    identity = await db.get(Identity, identity_id)
    if identity is not None and identity.email:
        return str(identity.email).strip()
    return None


def _dedupe_key(
    template_key: str,
    reference_type: str | None,
    reference_id: str | None,
    address: str | None,
    extra: str | None = None,
) -> str:
    parts = [template_key, reference_type or "-", reference_id or "-", address or "-", extra or "-"]
    return ":".join(parts)[:255]


def _recipient_ref(recipient: Any) -> str | None:
    """Who the recipient is when no address is known (keeps address-less recipients apart)."""
    pk = getattr(recipient, "id", None)
    if pk is None:
        return None
    return f"{type(recipient).__name__.lower()}-{pk}"


async def _insert(db: AsyncSession, row: EmailMessage, dedupe: str) -> NotifyResult:
    """Add ``row`` inside a savepoint; a colliding unique key returns the existing row.

    A colliding key (a concurrent writer, or a reused reference id) must neither roll back the
    caller's transaction nor leave the session unusable. ``db.rollback()`` here would discard the
    caller's pending writes and expire every ORM object, which turns the next attribute access
    into MissingGreenlet.
    """
    try:
        async with db.begin_nested():
            db.add(row)
            await db.flush()
    except IntegrityError:
        # A concurrent writer queued the same reminder first: the unique dedupe key wins.
        existing_row = await db.scalar(
            select(EmailMessage).where(EmailMessage.dedupe_key == dedupe)
        )
        return NotifyResult(existing_row, duplicate=True)
    return NotifyResult(row)


async def notify(
    db: AsyncSession,
    recipient: Any,
    template_key: str,
    context: dict[str, Any] | None = None,
    *,
    reference_type: str | None = None,
    reference_id: int | str | None = None,
    dedupe_extra: str | None = None,
    respect_settings: bool = True,
) -> NotifyResult:
    """Queue one message. Never raises for a missing or invalid address.

    Every row carries the dedupe key — the early ``skipped`` ones included. Before 0.9.0 a skipped
    row had no key, so ``sweep_completed_campaigns`` never found it and re-queued one skipped
    creator mail per 30 s tick for every closed campaign.
    """
    from app.services.email.settings_service import redact_context

    context = context or {}
    address, identity_context = _normalize_recipient(recipient)
    if not address and not isinstance(recipient, str):
        address = await resolve_recipient(db, recipient)
    merged = {**identity_context, **context}
    # Optional branding (Phase K) rides in the render context; templates degrade without it.
    from app.services.email.branding import load_branding

    branding = await load_branding(db)
    if branding:
        merged["branding"] = branding
    reference = str(reference_id) if reference_id is not None else None
    dedupe = _dedupe_key(
        template_key, reference_type, reference, address or _recipient_ref(recipient), dedupe_extra
    )
    existing = await db.scalar(select(EmailMessage.id).where(EmailMessage.dedupe_key == dedupe))
    if existing is not None:
        return NotifyResult(await db.get(EmailMessage, existing), duplicate=True)

    skip_reason: str | None = None
    if respect_settings:
        from app.services.email.settings_service import resolve_config

        config = await resolve_config(db)
        if not config.enabled or not config.configured:
            skip_reason = SKIP_DISABLED
    if skip_reason is None and not address:
        skip_reason = SKIP_NO_RECIPIENT
    if skip_reason is None and not _valid_address(address):
        skip_reason = SKIP_INVALID_RECIPIENT
    if skip_reason is not None:
        row = EmailMessage(
            dedupe_key=dedupe,
            to=[address] if address else [],
            cc=[],
            subject="",
            body_text="",
            template_key=template_key,
            context=redact_context(merged),
            reference_type=reference_type,
            reference_id=reference,
            status="skipped",
            skip_reason=skip_reason,
            attempts=0,
            next_attempt_at=utcnow(),
        )
        return await _insert(db, row, dedupe)

    try:
        subject, body_text, body_html = render(template_key, merged)
    except KeyError:
        logger.error("Unknown email template %s", template_key)
        raise
    row = EmailMessage(
        dedupe_key=dedupe,
        to=[address],
        cc=[],
        subject=subject or template_key,
        body_text=body_text,
        body_html=body_html,
        template_key=template_key,
        context=redact_context(merged),
        reference_type=reference_type,
        reference_id=reference,
        status="pending",
        attempts=0,
        next_attempt_at=utcnow(),
    )
    return await _insert(db, row, dedupe)


def backoff_for(attempts: int) -> timedelta:
    """Delay before the next attempt (``attempts`` = failures so far)."""
    if attempts <= 0:
        return timedelta(minutes=1)
    index = min(attempts - 1, len(BACKOFF_MINUTES) - 1)
    return timedelta(minutes=BACKOFF_MINUTES[index])


def _public_status(status: str | None) -> str:
    """Map the in-flight ``sending`` state back to ``pending`` for API consumers."""
    return "pending" if status == "sending" else (status or "pending")


async def claim_due(
    db: AsyncSession,
    *,
    limit: int = PUMP_LIMIT,
    now: datetime | None = None,
    only_id: int | None = None,
) -> list[int]:
    """Flip up to ``limit`` due ``pending`` rows to ``sending``, one compare-and-set each.

    The CAS is on the status: a second worker that read the same row matches nothing, so a
    message can only be claimed once. ``sending`` is the in-flight state; the API maps it back
    to ``pending`` (see ``_public_status``), so the documented status set stays
    ``pending | sent | failed | cancelled | skipped``.

    ``only_id`` restricts the claim to one row, so a caller that needs a specific message
    delivered now (the admin test message) is not starved by an unrelated older row.
    """
    moment = now or utcnow()
    query = (
        select(EmailMessage.id)
        .where(EmailMessage.status == "pending", EmailMessage.next_attempt_at <= moment)
        .order_by(EmailMessage.next_attempt_at, EmailMessage.id)
    )
    if only_id is not None:
        query = query.where(EmailMessage.id == only_id)
    candidates = (await db.execute(query.limit(limit))).scalars()
    claimed: list[int] = []
    for message_id in candidates:
        result = await db.execute(
            update(EmailMessage)
            .where(EmailMessage.id == message_id, EmailMessage.status == "pending")
            .values(status="sending", last_attempt_at=moment)
        )
        if result.rowcount == 1:
            claimed.append(int(message_id))
    await db.flush()
    return claimed


async def _finish_row(db: AsyncSession, row: EmailMessage, **values: Any) -> None:
    for key, value in values.items():
        setattr(row, key, value)
    await db.flush()


async def _pump_batch(
    db: AsyncSession,
    config: ResolvedEmailConfig,
    *,
    limit: int,
    now: datetime | None = None,
    only_id: int | None = None,
) -> dict[str, int]:
    """Claim and deliver due messages; the caller commits."""
    stats = {
        "claimed": 0,
        "sent": 0,
        "skipped": 0,
        "failed": 0,
        "retried": 0,
        "cancelled": 0,
    }
    claimed = await claim_due(db, limit=limit, now=now, only_id=only_id)
    stats["claimed"] = len(claimed)
    if not claimed:
        return stats
    rows = (
        (await db.execute(select(EmailMessage).where(EmailMessage.id.in_(claimed)))).scalars().all()
    )
    rows.sort(key=lambda row: row.id)
    for row in rows:
        row.attempts = int(row.attempts or 0) + 1
        row.last_attempt_at = now or utcnow()
        if config.dev_sink == "outbox_only":
            await _finish_row(db, row, status="skipped", skip_reason=SKIP_DEV_SINK, sent_at=None)
            stats["skipped"] += 1
            continue
        result = await sender.send_message(
            config,
            to=list(row.to),
            subject=row.subject,
            body_text=row.body_text,
            body_html=row.body_html,
            message_id=new_message_id(config.from_email)
            if row.message_id is None
            else row.message_id,
        )
        if result.ok:
            await _finish_row(
                db,
                row,
                status="sent",
                sent_at=now or utcnow(),
                message_id=result.message_id,
                last_error=None,
                last_error_code=None,
                skip_reason=None,
            )
            stats["sent"] += 1
        elif result.error_code == "rejected" or int(row.attempts or 0) >= MAX_ATTEMPTS:
            await _finish_row(
                db,
                row,
                status="failed",
                last_error_code=result.error_code,
                last_error=result.error,
                next_attempt_at=now or utcnow(),
            )
            stats["failed"] += 1
        else:
            moment = now or utcnow()
            await _finish_row(
                db,
                row,
                status="pending",
                last_error_code=result.error_code,
                last_error=result.error,
                next_attempt_at=moment + backoff_for(int(row.attempts or 0)),
            )
            stats["retried"] += 1
    return stats


async def pump(
    db: AsyncSession,
    *,
    limit: int = PUMP_LIMIT,
    now: datetime | None = None,
    only_id: int | None = None,
) -> dict[str, int]:
    """Deliver due messages. Commits; safe to call from the scheduler or an admin endpoint."""
    from app.services.email.settings_service import resolve_config

    config = await resolve_config(db)
    if not config.enabled or not config.configured:
        # Nothing to do; do not even claim, so a disabled instance keeps its queue intact.
        return {
            "claimed": 0,
            "sent": 0,
            "skipped": 0,
            "failed": 0,
            "retried": 0,
            "cancelled": 0,
        }
    stats = await _pump_batch(db, config, limit=limit, now=now, only_id=only_id)
    await db.commit()
    return stats


async def resend(db: AsyncSession, message_id: int) -> EmailMessage | None:
    """Re-queue a message (admin action) and return it, or None when it does not exist."""
    row = await db.get(EmailMessage, message_id)
    if row is None:
        return None
    row.status = "pending"
    row.skip_reason = None
    row.last_error = None
    row.last_error_code = None
    row.attempts = 0
    row.next_attempt_at = utcnow()
    row.dedupe_key = None
    await db.flush()
    return row


async def pending_count(db: AsyncSession) -> int:
    return int(
        await db.scalar(
            select(func.count()).select_from(EmailMessage).where(EmailMessage.status == "pending")
        )
        or 0
    )


# Process-wide guard so the scheduler never runs two pumps at once.
_pump_lock = asyncio.Lock()


async def pump_with_lock(db: AsyncSession, *, limit: int = PUMP_LIMIT) -> dict[str, int]:
    """Pump under a process-wide lock (the scheduler tick's entry point)."""
    if _pump_lock.locked():
        return {
            "claimed": 0,
            "sent": 0,
            "skipped": 0,
            "failed": 0,
            "retried": 0,
            "cancelled": 0,
        }
    async with _pump_lock:
        return await pump(db, limit=limit)
