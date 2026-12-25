"""Notification policy endpoints: list, update, templates, reset, preview."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.core.auth import AdminUser, CurrentUser, ReadUser
from app.db import get_db
from app.models.notifications import (
    NotificationPolicy,
    NotificationTemplate,
    default_intro,
    default_subject,
)
from app.schemas.governance import PlaceholderOut, PolicyIn, PolicyOut, TemplateIn, TemplateOut
from app.services import policies as service

router = APIRouter(prefix="/api/notifications", tags=["notification-policies"])


def _client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else None


def _label(policy: NotificationPolicy) -> PolicyOut:
    max_label = (
        f"Stop after {policy.max_repeats} repeat(s)"
        if policy.max_repeats is not None
        else "Repeat until acted upon"
    )
    escalate_label = (
        f"Escalate after {policy.escalate_after_repeats} repeat(s)"
        if policy.escalate_after_repeats is not None
        else "Never escalate"
    )
    return PolicyOut(
        event_key=policy.event_key,
        label=service.label_for(policy.event_key),
        enabled=bool(policy.enabled),
        repeat_every=int(policy.repeat_every or 1),
        repeat_unit=policy.repeat_unit,
        repeat_label=service.humanize_interval(policy.repeat_every, policy.repeat_unit),
        max_repeats=policy.max_repeats,
        max_label=max_label,
        escalate_after_repeats=policy.escalate_after_repeats,
        escalate_label=escalate_label,
        subject=policy.subject,
        intro_text=policy.intro_text,
        default_subject=default_subject(policy.event_key),
        default_intro_text=default_intro(policy.event_key),
    )


async def _load(db: AsyncSession, event_key: str) -> NotificationPolicy:
    await service.ensure_seeded(db)
    row = await db.scalar(
        select(NotificationPolicy).where(NotificationPolicy.event_key == event_key)
    )
    if row is None:
        raise HTTPException(404, "Unknown notification event")
    return row


@router.get("/policies", response_model=list[PolicyOut])
async def list_policies(db: Annotated[AsyncSession, Depends(get_db)], _user: CurrentUser) -> Any:
    await service.ensure_seeded(db)
    rows = (await db.execute(select(NotificationPolicy).order_by(NotificationPolicy.id))).scalars()
    return [_label(row) for row in rows]


@router.put("/policies/{event_key}", response_model=PolicyOut)
async def update_policy(
    event_key: str,
    payload: PolicyIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> Any:
    row = await _load(db, event_key)
    before = {
        "enabled": row.enabled,
        "repeat_every": row.repeat_every,
        "repeat_unit": row.repeat_unit,
        "max_repeats": row.max_repeats,
        "escalate_after_repeats": row.escalate_after_repeats,
        "subject": row.subject,
        "intro_text": row.intro_text,
    }
    if (
        payload.max_repeats is not None
        and payload.escalate_after_repeats is not None
        and payload.escalate_after_repeats > payload.max_repeats
    ):
        raise HTTPException(
            422, "Escalation cannot happen after the policy has already stopped repeating"
        )
    row.enabled = payload.enabled
    row.repeat_every = payload.repeat_every
    row.repeat_unit = payload.repeat_unit
    row.max_repeats = payload.max_repeats
    row.escalate_after_repeats = payload.escalate_after_repeats
    row.subject = payload.subject
    row.intro_text = payload.intro_text
    await db.flush()
    await append_audit(
        db,
        actor=admin.username,
        action="notification.policy_update",
        entity_type="notification_policy",
        entity_id=row.id,
        details={"event_key": event_key, "before": before, "after": payload.model_dump()},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return _label(row)


@router.post("/policies/reset", response_model=list[PolicyOut])
async def reset_all_policies(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> Any:
    await service.ensure_seeded(db)
    rows = (await db.execute(select(NotificationPolicy))).scalars().all()
    for row in rows:
        seeded = service.default_policy(row.event_key)
        row.enabled = bool(seeded["enabled"])
        row.repeat_every = int(seeded["repeat_every"])
        row.repeat_unit = str(seeded["repeat_unit"])
        row.max_repeats = seeded["max_repeats"]
        row.escalate_after_repeats = seeded["escalate_after_repeats"]
        row.subject = str(seeded["subject"])
        row.intro_text = str(seeded["intro_text"])
    await db.flush()
    await append_audit(
        db,
        actor=admin.username,
        action="notification.policy_reset",
        entity_type="notification_policy",
        entity_id=0,
        details={"events": [row.event_key for row in rows]},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return [_label(row) for row in rows]


@router.post("/policies/{event_key}/reset", response_model=PolicyOut)
async def reset_policy(
    event_key: str,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> Any:
    row = await _load(db, event_key)
    seeded = service.default_policy(event_key)
    row.enabled = bool(seeded["enabled"])
    row.repeat_every = int(seeded["repeat_every"])
    row.repeat_unit = str(seeded["repeat_unit"])
    row.max_repeats = seeded["max_repeats"]
    row.escalate_after_repeats = seeded["escalate_after_repeats"]
    row.subject = str(seeded["subject"])
    row.intro_text = str(seeded["intro_text"])
    await db.flush()
    await append_audit(
        db,
        actor=admin.username,
        action="notification.policy_reset",
        entity_type="notification_policy",
        entity_id=row.id,
        details={"event_key": event_key},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return _label(row)


def _template_out(row: NotificationTemplate) -> TemplateOut:
    return TemplateOut(
        event_key=row.event_key,
        label=service.label_for(row.event_key),
        subject=row.subject,
        intro_text=row.intro_text,
    )


@router.get("/placeholders", response_model=list[PlaceholderOut])
async def list_placeholders(_user: CurrentUser) -> Any:
    """The placeholder catalogue the templates render with, so the UI never hard-codes it."""
    return [PlaceholderOut(name=name, help=help) for name, help in service.placeholder_catalogue()]


@router.get("/templates", response_model=list[TemplateOut])
async def list_templates(db: Annotated[AsyncSession, Depends(get_db)], _user: CurrentUser) -> Any:
    await service.ensure_seeded(db)
    rows = (await db.execute(select(NotificationTemplate))).scalars().all()
    return [_template_out(row) for row in rows]


@router.put("/templates/{event_key}", response_model=TemplateOut)
async def update_template(
    event_key: str,
    payload: TemplateIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> Any:
    await service.ensure_seeded(db)
    row = await db.scalar(
        select(NotificationTemplate).where(NotificationTemplate.event_key == event_key)
    )
    if row is None:
        raise HTTPException(404, "Unknown notification event")
    row.subject = payload.subject
    row.intro_text = payload.intro_text
    await db.flush()
    await append_audit(
        db,
        actor=admin.username,
        action="notification.template_update",
        entity_type="notification_template",
        entity_id=row.id,
        details={"event_key": event_key, "subject": payload.subject},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return _template_out(row)


@router.post("/templates/reset", response_model=list[TemplateOut])
async def reset_templates(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> Any:
    await service.ensure_seeded(db)
    rows = (await db.execute(select(NotificationTemplate))).scalars().all()
    for row in rows:
        row.subject = default_subject(row.event_key)
        row.intro_text = default_intro(row.event_key)
    await db.flush()
    await append_audit(
        db,
        actor=admin.username,
        action="notification.template_reset",
        entity_type="notification_template",
        entity_id=0,
        details={"events": [row.event_key for row in rows]},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return [_template_out(row) for row in rows]


@router.get("/states", response_model=dict)
async def list_states(
    db: Annotated[AsyncSession, Depends(get_db)],
    user: ReadUser,
    event_key: str | None = None,
    open: bool = Query(default=True),
    open_only: bool | None = Query(default=None),
) -> Any:
    """Reminder states (admin/auditor): what is scheduled, for whom, and how often it has fired."""
    return await service.list_states(
        db, event_key=event_key, open_only=open_only if open_only is not None else open
    )


@router.post("/scan", response_model=dict)
async def run_scan(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> Any:
    """Run one notification scan now (smokes/tests); audit the trigger."""
    result = await service.notification_scan(db)
    await append_audit(
        db,
        actor=admin.username,
        action="notification.scan",
        entity_type="notification_policy",
        entity_id=0,
        details=dict(result),
        ip_address=_client_ip(request),
    )
    await db.commit()
    return result


@router.post("/preview", response_model=dict)
async def preview_text(payload: TemplateIn, _user: CurrentUser) -> dict[str, Any]:
    """Render a subject/intro with sample data so the admin sees the result before saving."""
    sample = {
        "app_name": "Simplified-IAM",
        "recipient_name": "Alex Example",
        "identity_name": "Pat Example",
        "item_name": "Admin Portal",
        "source_name": "HR CSV",
        "campaign_name": "Q1 access review",
        "due_date": "31 March 2026",
        "occurrence": 2,
        "link": "http://localhost:8095/reviews",
        "pending_count": 3,
    }
    rendered = service.render_text(payload.subject, payload.intro_text, sample)
    return {"subject": rendered.subject, "intro": rendered.intro}
