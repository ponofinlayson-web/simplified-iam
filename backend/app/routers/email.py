"""Email endpoints: settings, presets, connection test, test message, delivery log, pump.

Read access (settings masked, presets, the delivery log) is granted to every authenticated
role; every write is admin-only and audited. Secret fields are write-only: no endpoint ever
returns a stored password or client secret, and no audit detail carries one.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.core.auth import AdminUser, ReadUser
from app.db import get_db
from app.models.email import EmailMessage
from app.models.mixins import utcnow
from app.schemas.email import (
    EmailMessageDetail,
    EmailMessageList,
    EmailMessageOut,
    EmailSettingsIn,
    EmailSettingsOut,
    NotificationSettingsIn,
    NotificationSettingsOut,
    PresetOut,
    PumpOut,
    ResendOut,
    ResetOut,
    TestConnectionOut,
    TestConnectionStep,
    TestMessageIn,
    TestMessageOut,
)
from app.services.email import outbox, sender
from app.services.email.presets import presets_out
from app.services.email.settings_service import (
    apply_notification_settings,
    apply_settings,
    apply_to_config,
    notification_settings_out,
    reset_settings,
    resolve_config,
    settings_out,
)
from app.services.email.templates import render

router = APIRouter(prefix="/api/email", tags=["email"])

VERIFY_WARNING = (
    "TLS verification is off: the connection can be intercepted. Only do this for a relay "
    "with a self-signed certificate you trust."
)


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    return (
        forwarded.split(",")[0].strip()
        if forwarded
        else (request.client.host if request.client else "unknown")
    )


def _steps_payload(result: sender.TestConnectionResult) -> list[TestConnectionStep]:
    return [
        TestConnectionStep(step=item.step, ok=item.ok, detail=item.detail) for item in result.steps
    ]


@router.get("/settings", response_model=EmailSettingsOut)
async def read_email_settings(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> EmailSettingsOut:
    """Effective configuration (DB row, else environment). Secrets are never returned."""
    return settings_out(await resolve_config(db))


@router.put("/settings", response_model=EmailSettingsOut)
async def update_email_settings(
    payload: EmailSettingsIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> EmailSettingsOut:
    """Persist the singleton. A save always creates the DB row (``source = db``)."""
    row, changes = await apply_settings(db, payload, actor=admin.username)
    await append_audit(
        db,
        actor=admin.username,
        action="email.settings_update",
        entity_type="email_settings",
        entity_id="app",
        details={"changes": changes, "verify_tls": bool(row.verify_tls)},
        ip_address=_client_ip(request),
    )
    await db.commit()
    sender.clear_token_cache()
    return settings_out(await resolve_config(db))


@router.delete("/settings", response_model=ResetOut)
async def reset_email_settings(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> ResetOut:
    """Hand email configuration back to the environment (deletes the DB singleton)."""
    removed = await reset_settings(db)
    if removed:
        await append_audit(
            db,
            actor=admin.username,
            action="email.settings_reset",
            entity_type="email_settings",
            entity_id="app",
            details={"reset": True},
            ip_address=_client_ip(request),
        )
    await db.commit()
    sender.clear_token_cache()
    config = await resolve_config(db)
    return ResetOut(reset=removed, source=config.source)


@router.get("/presets", response_model=list[PresetOut])
async def list_presets(_: ReadUser) -> list[PresetOut]:
    """Provider presets: pre-fill values plus the vendor note and documentation link."""
    return [PresetOut.model_validate(item) for item in presets_out()]


@router.post("/test-connection", response_model=TestConnectionOut)
async def test_connection(
    payload: EmailSettingsIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> TestConnectionOut:
    """Walk resolve → connect → starttls/tls → auth → quit without sending anything."""
    config = await resolve_config(db)
    candidate = apply_to_config(config, payload)
    result = await sender.run_in_thread(sender.test_connection, candidate)
    await append_audit(
        db,
        actor=admin.username,
        action="email.test_connection",
        entity_type="email_settings",
        entity_id="app",
        details={
            "ok": result.ok,
            "host": candidate.host,
            "port": candidate.port,
            "security": candidate.security,
            "auth": candidate.auth,
            "error_code": result.error_code,
        },
        ip_address=_client_ip(request),
    )
    await db.commit()
    if result.ok:
        # A successful diagnostic marks the persisted configuration as verified.
        stored = await apply_verification(db, admin.username)
        if stored is not None:
            await db.commit()
    return TestConnectionOut(
        ok=result.ok,
        steps=_steps_payload(result),
        error_code=result.error_code,
        message=result.message,
    )


async def apply_verification(db: AsyncSession, actor: str) -> Any:
    """Stamp ``verified_at`` on the persisted row when the tested config is the stored one."""
    from app.services.email.settings_service import db_settings

    row = await db_settings(db)
    if row is None:
        return None
    row.verified_at = utcnow()
    row.updated_by = row.updated_by or actor
    await db.flush()
    return row


@router.post("/test-message", response_model=TestMessageOut, status_code=201)
async def send_test_message(
    payload: TestMessageIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> TestMessageOut:
    """Queue the admin test message and deliver it immediately, so the result is visible."""
    config = await resolve_config(db)
    if not config.configured:
        raise HTTPException(status_code=409, detail="Configure email before sending a test message")
    subject, body_text, body_html = render(
        "test_message", {"recipient": payload.to, "sent_at": utcnow().isoformat()}
    )
    message_id = outbox.new_message_id(config.from_email)
    row = EmailMessage(
        to=[payload.to],
        cc=[],
        subject=subject,
        body_text=body_text,
        body_html=body_html,
        template_key="test_message",
        context={"recipient": payload.to},
        reference_type="test",
        reference_id=None,
        status="pending",
        attempts=0,
        next_attempt_at=utcnow(),
        message_id=message_id,
    )
    db.add(row)
    await db.flush()
    await append_audit(
        db,
        actor=admin.username,
        action="email.test",
        entity_type="email_message",
        entity_id=row.id,
        details={"to": payload.to, "subject": subject},
        ip_address=_client_ip(request),
    )
    await db.commit()
    # Deliver right away (the operator is waiting); a failure is reported, not raised.
    if config.dev_sink == "outbox_only":
        row.status = "skipped"
        row.skip_reason = outbox.SKIP_DEV_SINK
        await db.commit()
    else:
        # Deliver *this* row, not "the oldest due row": a leftover pending row (for example a
        # launch mail for a deleted campaign) would otherwise win the single claim and leave
        # the operator's test message unsent.
        result = await outbox.pump(db, limit=1, only_id=row.id)
        if result["sent"] == 0 and row.status == "pending":
            row.status = "failed"
            row.last_error = "The test message could not be delivered."
            await db.commit()
    await db.refresh(row)
    return TestMessageOut(
        id=row.id,
        to=list(row.to),
        subject=row.subject,
        status=row.status,
        message_id=row.message_id,
    )


@router.get("/messages", response_model=EmailMessageList)
async def list_messages(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
    status: str | None = Query(default=None),
    template: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> EmailMessageList:
    """The delivery log, newest first, filtered by status and template."""
    query = select(EmailMessage)
    count_query = select(func.count()).select_from(EmailMessage)
    if status:
        query = query.where(EmailMessage.status == status)
        count_query = count_query.where(EmailMessage.status == status)
    if template:
        query = query.where(EmailMessage.template_key == template)
        count_query = count_query.where(EmailMessage.template_key == template)
    total = int(await db.scalar(count_query) or 0)
    rows = (
        (await db.execute(query.order_by(EmailMessage.id.desc()).limit(limit).offset(offset)))
        .scalars()
        .all()
    )
    return EmailMessageList(
        items=[EmailMessageOut.model_validate(row, from_attributes=True) for row in rows],
        total=total,
    )


@router.get("/messages/{message_id}", response_model=EmailMessageDetail)
async def get_message(
    message_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> EmailMessageDetail:
    """One message with its rendered bodies and the redacted context."""
    row = await db.get(EmailMessage, message_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Message not found")
    return EmailMessageDetail.model_validate(row, from_attributes=True)


@router.post("/messages/{message_id}/resend", response_model=ResendOut)
async def resend_message(
    message_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> ResendOut:
    """Re-queue a message for delivery (attempts and error state are reset)."""
    row = await outbox.resend(db, message_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Message not found")
    await append_audit(
        db,
        actor=admin.username,
        action="email.resend",
        entity_type="email_message",
        entity_id=row.id,
        details={"to": list(row.to), "template": row.template_key},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return ResendOut(id=row.id, status=row.status, attempts=row.attempts)


@router.post("/pump", response_model=PumpOut)
async def pump_messages(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
    limit: int = Query(default=50, ge=1, le=200),
) -> PumpOut:
    """Deliver due messages now (operators and smoke tests use this instead of waiting)."""
    stats = await outbox.pump(db, limit=limit)
    await append_audit(
        db,
        actor=admin.username,
        action="email.pump",
        entity_type="email_settings",
        entity_id="app",
        details={**stats},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return PumpOut(**stats)


@router.get("/notification-settings", response_model=NotificationSettingsOut)
async def read_notification_settings(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> NotificationSettingsOut:
    """Per-event mail toggles and the reminder schedule."""
    from app.services.email.settings_service import notification_settings

    return notification_settings_out(await notification_settings(db))


@router.put("/notification-settings", response_model=NotificationSettingsOut)
async def update_notification_settings(
    payload: NotificationSettingsIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> NotificationSettingsOut:
    """Update the notification toggles (audited)."""
    row = await apply_notification_settings(db, payload)
    await append_audit(
        db,
        actor=admin.username,
        action="email.notification_settings",
        entity_type="notification_settings",
        entity_id="app",
        details={"changes": payload.model_dump()},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return notification_settings_out(row)


def message_row_to_out(row: EmailMessage) -> EmailMessageOut:
    """Serialise one delivery-log row (kept public for the notifications router)."""
    return EmailMessageOut.model_validate(row, from_attributes=True)


def parse_when(value: datetime | None) -> str | None:
    """ISO-8601 rendering used by the audit details."""
    return value.isoformat() if isinstance(value, datetime) else None
