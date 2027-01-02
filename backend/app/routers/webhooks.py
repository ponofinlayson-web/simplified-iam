"""Outbound webhooks + the event stream / catalog routes (Phase Q)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.core.auth import AdminUser, ReadUser
from app.core.net import assert_outbound_url
from app.db import get_db
from app.models.integrations import Webhook, WebhookEvent
from app.schemas.integrations import (
    EventList,
    EventOut,
    TestResult,
    WebhookCreated,
    WebhookIn,
    WebhookList,
    WebhookOut,
    WebhookUpdate,
)
from app.services import webhooks as webhooks_service
from app.services.events_catalog import catalog

router = APIRouter(tags=["webhooks"])


def _client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    return forwarded.split(",")[0].strip() if forwarded else None


def _out(row: Webhook) -> WebhookOut:
    return WebhookOut(
        id=row.id,
        name=row.name,
        url=row.url,
        enabled=row.enabled,
        events=list(row.events or []),
        has_secret=row.has_secret,
        created_by=row.created_by,
        last_delivery_at=row.last_delivery_at,
        last_error=row.last_error,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _validate_url(url: str) -> None:
    """SSRF-guard the webhook URL (the server POSTs to it)."""
    try:
        assert_outbound_url(url)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/events", response_model=EventList)
async def list_events(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
    webhook_id: int | None = None,
    event_type: str | None = None,
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> EventList:
    """The event stream feed: outbox rows, newest first (admin/auditor)."""
    query = select(WebhookEvent)
    count_query = select(func.count()).select_from(WebhookEvent)
    filters = [
        column == value
        for column, value in (
            (WebhookEvent.webhook_id, webhook_id),
            (WebhookEvent.event_type, event_type),
            (WebhookEvent.status, status_filter),
        )
        if value is not None
    ]
    for condition in filters:
        query = query.where(condition)
        count_query = count_query.where(condition)
    total = int(await db.scalar(count_query) or 0)
    rows = (
        (await db.execute(query.order_by(WebhookEvent.id.desc()).limit(limit).offset(offset)))
        .scalars()
        .all()
    )
    items = [
        EventOut(
            id=row.id,
            webhook_id=row.webhook_id,
            audit_entry_id=row.audit_entry_id,
            event_type=row.event_type,
            status=row.status,
            attempts=row.attempts,
            next_attempt_at=row.next_attempt_at,
            last_error=row.last_error,
            delivered_at=row.delivered_at,
            created_at=row.created_at,
            payload=dict(row.payload or {}),
        )
        for row in rows
    ]
    return EventList(items=items, total=total)


@router.get("/api/events/catalog")
async def event_catalog(_: ReadUser) -> list[dict]:
    """The event catalog: domains, descriptions and today's known actions."""
    return catalog()


@router.get("/api/webhooks", response_model=WebhookList)
async def list_webhooks(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> WebhookList:
    rows = (await db.execute(select(Webhook).order_by(Webhook.id))).scalars().all()
    return WebhookList(items=[_out(row) for row in rows], total=len(rows))


@router.post("/api/webhooks", response_model=WebhookCreated, status_code=201)
async def create_webhook(
    payload: WebhookIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> WebhookCreated:
    _validate_url(payload.url)
    row = Webhook(
        name=payload.name,
        url=payload.url,
        enabled=payload.enabled,
        events=list(payload.events),
        secret=payload.secret,
        created_by=admin.username,
    )
    db.add(row)
    await db.flush()
    await append_audit(
        db,
        actor=admin.username,
        action="webhook.created",
        entity_type="webhook",
        entity_id=row.id,
        details={"name": row.name, "url": row.url, "events": row.events, "enabled": row.enabled},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return WebhookCreated(
        id=row.id,
        name=row.name,
        url=row.url,
        enabled=row.enabled,
        events=list(row.events or []),
        has_secret=row.has_secret,
        created_at=row.created_at,
    )


async def _load(db: AsyncSession, webhook_id: int) -> Webhook:
    row = await db.get(Webhook, webhook_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Webhook not found")
    return row


@router.put("/api/webhooks/{webhook_id}", response_model=WebhookOut)
async def update_webhook(
    webhook_id: int,
    payload: WebhookUpdate,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> WebhookOut:
    row = await _load(db, webhook_id)
    changes: dict = {}
    if payload.url is not None and payload.url != row.url:
        _validate_url(payload.url)
        row.url = payload.url
        changes["url"] = payload.url
    if payload.name is not None and payload.name != row.name:
        row.name = payload.name
        changes["name"] = payload.name
    if payload.events is not None:
        row.events = list(payload.events)
        changes["events"] = row.events
    if payload.enabled is not None and payload.enabled != row.enabled:
        row.enabled = payload.enabled
        changes["enabled"] = payload.enabled
    if payload.secret is not None:
        row.secret = payload.secret
        changes["secret"] = "***"
    await append_audit(
        db,
        actor=admin.username,
        action="webhook.updated",
        entity_type="webhook",
        entity_id=row.id,
        details={"changes": changes},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return _out(row)


@router.delete("/api/webhooks/{webhook_id}", status_code=204)
async def delete_webhook(
    webhook_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> None:
    row = await _load(db, webhook_id)
    await append_audit(
        db,
        actor=admin.username,
        action="webhook.deleted",
        entity_type="webhook",
        entity_id=row.id,
        details={"name": row.name},
        ip_address=_client_ip(request),
    )
    await db.delete(row)
    await db.commit()


@router.post("/api/webhooks/{webhook_id}/test", response_model=TestResult)
async def test_webhook(
    webhook_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> TestResult:
    row = await _load(db, webhook_id)
    ok, error = await webhooks_service.send_test(db, row, admin.username)
    await append_audit(
        db,
        actor=admin.username,
        action="webhook.tested",
        entity_type="webhook",
        entity_id=row.id,
        details={"ok": ok, "error": error},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return TestResult(ok=ok, error=error)


@router.get("/api/webhooks/{webhook_id}/deliveries", response_model=EventList)
async def list_deliveries(
    webhook_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> EventList:
    await _load(db, webhook_id)
    count_query = (
        select(func.count()).select_from(WebhookEvent).where(WebhookEvent.webhook_id == webhook_id)
    )
    total = int(await db.scalar(count_query) or 0)
    rows = (
        (
            await db.execute(
                select(WebhookEvent)
                .where(WebhookEvent.webhook_id == webhook_id)
                .order_by(WebhookEvent.id.desc())
                .limit(limit)
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )
    items = [
        EventOut(
            id=row.id,
            webhook_id=row.webhook_id,
            audit_entry_id=row.audit_entry_id,
            event_type=row.event_type,
            status=row.status,
            attempts=row.attempts,
            next_attempt_at=row.next_attempt_at,
            last_error=row.last_error,
            delivered_at=row.delivered_at,
            created_at=row.created_at,
            payload=dict(row.payload or {}),
        )
        for row in rows
    ]
    return EventList(items=items, total=total)
