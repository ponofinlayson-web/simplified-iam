"""Scoped notification rules (Phase K): list, create, update, delete.

A rule adds recipients and/or overrides the subject/intro for one event within a scope
(``all`` | ``source`` | ``access_profile`` | ``privileged_only``). Writes are administrator-only
and audited; reads are any authenticated user.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.core.auth import AdminUser, CurrentUser
from app.db import get_db
from app.models.access_profile import AccessProfile
from app.models.identity import Identity
from app.models.notifications import NotificationRule
from app.models.source import DataSource
from app.schemas.governance import RuleIn, RuleList, RuleOut

router = APIRouter(prefix="/api/notifications/rules", tags=["notification-rules"])


def _client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else None


def _out(rule: NotificationRule) -> RuleOut:
    return RuleOut(
        id=rule.id,
        name=rule.name,
        event_key=rule.event_key,
        scope_kind=rule.scope_kind,
        source_id=rule.source_id,
        access_profile_id=rule.access_profile_id,
        extra_recipients=rule.extra_recipients or [],
        subject=rule.subject,
        intro_text=rule.intro_text,
        enabled=bool(rule.enabled),
    )


async def _verify_references(db: AsyncSession, payload: RuleIn) -> None:
    if payload.source_id is not None and await db.get(DataSource, payload.source_id) is None:
        raise HTTPException(422, "source_id does not exist")
    if (
        payload.access_profile_id is not None
        and await db.get(AccessProfile, payload.access_profile_id) is None
    ):
        raise HTTPException(422, "access_profile_id does not exist")
    for entry in payload.extra_recipients:
        if entry.identity_id is not None and await db.get(Identity, entry.identity_id) is None:
            raise HTTPException(422, f"identity_id {entry.identity_id} does not exist")


async def _load(db: AsyncSession, rule_id: int) -> NotificationRule:
    rule = await db.get(NotificationRule, rule_id)
    if rule is None:
        raise HTTPException(404, "Unknown notification rule")
    return rule


@router.get("", response_model=RuleList)
async def list_rules(
    db: Annotated[AsyncSession, Depends(get_db)], user: CurrentUser
) -> RuleList:
    rows = (await db.execute(select(NotificationRule).order_by(NotificationRule.id))).scalars()
    items = [_out(row) for row in rows]
    # Non-admin/auditor readers see the list, but the override text and recipients are masked.
    if user.role not in ("admin", "auditor"):
        for item in items:
            item.subject = None
            item.intro_text = None
            item.extra_recipients = []
    return RuleList(items=items, total=len(items))


@router.post("", response_model=RuleOut)
async def create_rule(
    payload: RuleIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> RuleOut:
    await _verify_references(db, payload)
    rule = NotificationRule(
        name=payload.name,
        event_key=payload.event_key,
        scope_kind=payload.scope_kind,
        source_id=payload.source_id,
        access_profile_id=payload.access_profile_id,
        extra_recipients=[
            entry.model_dump(exclude_none=True) for entry in payload.extra_recipients
        ],
        subject=payload.subject,
        intro_text=payload.intro_text,
        enabled=payload.enabled,
    )
    db.add(rule)
    await db.flush()
    await append_audit(
        db,
        actor=admin.username,
        action="notification.rule_create",
        entity_type="notification_rule",
        entity_id=rule.id,
        details=payload.model_dump(exclude_none=True),
        ip_address=_client_ip(request),
    )
    await db.commit()
    return _out(rule)


@router.put("/{rule_id}", response_model=RuleOut)
async def update_rule(
    rule_id: int,
    payload: RuleIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> RuleOut:
    rule = await _load(db, rule_id)
    await _verify_references(db, payload)
    before = _out(rule).model_dump()
    rule.name = payload.name
    rule.event_key = payload.event_key
    rule.scope_kind = payload.scope_kind
    rule.source_id = payload.source_id
    rule.access_profile_id = payload.access_profile_id
    rule.extra_recipients = [
        entry.model_dump(exclude_none=True) for entry in payload.extra_recipients
    ]
    rule.subject = payload.subject
    rule.intro_text = payload.intro_text
    rule.enabled = payload.enabled
    await db.flush()
    await append_audit(
        db,
        actor=admin.username,
        action="notification.rule_update",
        entity_type="notification_rule",
        entity_id=rule.id,
        details={"before": before, "after": payload.model_dump(exclude_none=True)},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return _out(rule)


@router.delete("/{rule_id}", response_model=dict[str, Any])
async def delete_rule(
    rule_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> dict[str, Any]:
    rule = await _load(db, rule_id)
    await db.delete(rule)
    await db.flush()
    await append_audit(
        db,
        actor=admin.username,
        action="notification.rule_delete",
        entity_type="notification_rule",
        entity_id=rule_id,
        details={"event_key": rule.event_key, "scope_kind": rule.scope_kind},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return {"ok": True}
