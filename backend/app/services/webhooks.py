"""Outbound webhooks: the outbox the audit emission hook feeds, plus the delivery pump.

Rules the tests pin down:

- ``enqueue_audit_event`` runs at the tail of ``append_audit`` (same transaction as the entry):
  a rolled-back write never emits, and a matching enabled webhook gets exactly one ``pending``
  row per entry. The hook never raises into the caller — a delivery-subsystem problem must not
  be able to roll back an already-claimed audit entry.
- **Claim**: ``UPDATE ... WHERE status='pending'`` flips a row to ``sending`` before delivery,
  so two workers never deliver the same event twice.
- **Signature**: HMAC-SHA256 of the raw body bytes with the webhook secret, sent as
  ``X-SIA-Signature: sha256=<hex>`` alongside ``X-SIA-Event-Id`` / ``X-SIA-Event-Type``.
- **Backoff**: 1, 5, 15, 60, 240 minutes (capped), then ``exhausted`` after 12 attempts.
- The URL is SSRF-guarded at save time and again at delivery time.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
from datetime import datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.net import assert_outbound_url
from app.models.integrations import (
    WEBHOOK_BACKOFF_MINUTES,
    WEBHOOK_MAX_ATTEMPTS,
    Webhook,
    WebhookEvent,
)
from app.models.mixins import utcnow
from app.services.events_catalog import event_matches

logger = logging.getLogger("simplified-iam.webhooks")

PUMP_LIMIT = 25
DELIVERY_TIMEOUT_SECONDS = 10


def webhook_backoff(attempts: int) -> timedelta:
    """Delay before the next delivery attempt (``attempts`` = failures so far)."""
    if attempts <= 0:
        return timedelta(minutes=1)
    index = min(attempts - 1, len(WEBHOOK_BACKOFF_MINUTES) - 1)
    return timedelta(minutes=WEBHOOK_BACKOFF_MINUTES[index])


def _event_payload(entry: Any, webhook_id: int) -> dict[str, Any]:
    """The JSON body of one event (the audit entry already had its details redacted)."""
    created = getattr(entry, "created_at", None)
    return {
        "id": int(entry.id),
        "event": entry.action,
        "actor": entry.actor,
        "entity_type": entry.entity_type,
        "entity_id": entry.entity_id,
        "details": entry.details or {},
        "created_at": created.isoformat() if created else None,
        "hash": entry.hash,
        "prev_hash": entry.prev_hash,
        "webhook_id": webhook_id,
    }


async def enqueue_audit_event(db: AsyncSession, entry: Any) -> int:
    """Queue one audit entry for every enabled webhook subscribed to its action.

    Called from ``append_audit`` inside the caller's transaction; returns the number of outbox
    rows enqueued. Failures are logged and swallowed: the audit entry is already claimed at
    this point, and losing an outbox row is strictly better than rolling back a caller's
    committed-side write.
    """
    enqueued = 0
    try:
        if not entry or not entry.action:
            return 0
        webhooks = (
            (await db.execute(select(Webhook).where(Webhook.enabled.is_(True)))).scalars().all()
        )
        for webhook in webhooks:
            if not event_matches(entry.action, list(webhook.events or [])):
                continue
            db.add(
                WebhookEvent(
                    webhook_id=webhook.id,
                    audit_entry_id=int(entry.id),
                    event_type=entry.action,
                    payload=_event_payload(entry, webhook.id),
                    status="pending",
                    attempts=0,
                    next_attempt_at=utcnow(),
                )
            )
            enqueued += 1
        if enqueued:
            await db.flush()
    except Exception:  # noqa: BLE001 - never break the caller's write (see docstring)
        logger.warning(
            "webhook enqueue failed for audit entry %s", getattr(entry, "id", "?"), exc_info=True
        )
    return enqueued


def sign_payload(secret: str, body: bytes) -> str:
    """HMAC-SHA256 of the raw body, hex-encoded (the ``sha256=`` header value)."""
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


async def claim_due(db: AsyncSession, *, limit: int = PUMP_LIMIT) -> list[int]:
    """Flip up to ``limit`` due ``pending`` rows to ``sending`` (one CAS each)."""
    moment = utcnow()
    candidates = (
        (
            await db.execute(
                select(WebhookEvent.id)
                .where(WebhookEvent.status == "pending", WebhookEvent.next_attempt_at <= moment)
                .order_by(WebhookEvent.next_attempt_at, WebhookEvent.id)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    claimed: list[int] = []
    for event_id in candidates:
        result = await db.execute(
            update(WebhookEvent)
            .where(WebhookEvent.id == event_id, WebhookEvent.status == "pending")
            .values(status="sending")
        )
        if result.rowcount == 1:
            claimed.append(int(event_id))
    await db.flush()
    return claimed


async def deliver_one(
    db: AsyncSession, row: WebhookEvent, webhook: Webhook, *, moment: datetime | None = None
) -> str:
    """Deliver one claimed row; returns ``delivered``/``pending``/``exhausted``."""
    now = moment or utcnow()
    row.attempts = int(row.attempts or 0) + 1
    try:
        assert_outbound_url(webhook.url)
    except RuntimeError as exc:
        row.status = "exhausted"
        row.last_error = f"url_blocked: {exc}"
        return row.status

    body = _serialize_payload(row.payload, now)
    headers = {
        "Content-Type": "application/json",
        "X-SIA-Event-Id": str(row.id),
        "X-SIA-Event-Type": row.event_type,
    }
    if webhook.secret:
        headers["X-SIA-Signature"] = f"sha256={sign_payload(webhook.secret, body)}"

    error: str | None = None
    try:
        async with httpx.AsyncClient(timeout=DELIVERY_TIMEOUT_SECONDS) as client:
            response = await client.post(webhook.url, content=body, headers=headers)
        if 200 <= response.status_code < 300:
            row.status = "delivered"
            row.delivered_at = now
            row.last_error = None
            webhook.last_delivery_at = now
            webhook.last_error = None
            return row.status
        error = f"http_{response.status_code}"
    except Exception as exc:  # noqa: BLE001 - transport failures become retry state
        error = str(exc) or exc.__class__.__name__

    row.last_error = error
    webhook.last_error = error
    if int(row.attempts) >= WEBHOOK_MAX_ATTEMPTS:
        row.status = "exhausted"
    else:
        row.status = "pending"
        row.next_attempt_at = now + webhook_backoff(int(row.attempts))
    return row.status


def _serialize_payload(payload: dict[str, Any], now: datetime) -> bytes:
    """Canonical JSON bytes with the delivery timestamp added (sorted keys = stable HMACs)."""
    from app.services.audit_service import canonical_json

    body = dict(payload)
    body.setdefault("sent_at", now.isoformat())
    return canonical_json(body).encode("utf-8")


async def pump(db: AsyncSession, *, limit: int = PUMP_LIMIT) -> dict[str, int]:
    """Deliver due webhook events. Commits; safe from the scheduler or an admin endpoint."""
    stats = {"claimed": 0, "delivered": 0, "retried": 0, "exhausted": 0}
    claimed = await claim_due(db, limit=limit)
    stats["claimed"] = len(claimed)
    if not claimed:
        await db.commit()
        return stats
    rows = (
        (await db.execute(select(WebhookEvent).where(WebhookEvent.id.in_(claimed)))).scalars().all()
    )
    webhooks = {int(row.id): row for row in (await db.execute(select(Webhook))).scalars().all()}
    rows.sort(key=lambda row: row.id)
    for row in rows:
        webhook = webhooks.get(int(row.webhook_id))
        if webhook is None:
            row.status = "exhausted"
            row.last_error = "webhook_deleted"
            stats["exhausted"] += 1
            continue
        result = await deliver_one(db, row, webhook)
        if result == "delivered":
            stats["delivered"] += 1
        elif result == "pending":
            stats["retried"] += 1
        else:
            stats["exhausted"] += 1
    await db.commit()
    return stats


async def send_test(db: AsyncSession, webhook: Webhook, actor: str) -> tuple[bool, str | None]:
    """One synchronous test delivery; returns (ok, error). Never raises for transport failures."""
    now = utcnow()
    payload = {
        "id": 0,
        "event": "webhook.tested",
        "actor": actor,
        "entity_type": "webhook",
        "entity_id": str(webhook.id),
        "details": {"test": True, "webhook_name": webhook.name},
        "created_at": now.isoformat(),
        "hash": "0" * 64,
        "prev_hash": "0" * 64,
        "webhook_id": webhook.id,
    }
    row = WebhookEvent(
        webhook_id=webhook.id,
        audit_entry_id=None,
        event_type="webhook.tested",
        payload=payload,
        status="sending",
        attempts=1,
        next_attempt_at=now,
    )
    db.add(row)
    await db.flush()
    status = await deliver_one(db, row, webhook, moment=now)
    await db.commit()
    return status == "delivered", row.last_error
