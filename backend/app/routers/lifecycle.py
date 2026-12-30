"""Lifecycle events (Phase L): the read-only global event log.

Read access follows the SPEC roles: administrators and auditors see every event, reviewers see
only their own identity's events. Events themselves are the record and are never written here.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import CurrentUser
from app.db import get_db
from app.models.identity import Identity
from app.models.lifecycle import LifecycleEvent
from app.models.source import DataSource
from app.schemas.lifecycle import LifecycleEventList, LifecycleEventOut
from app.services.requests.common import actor_identity_id

router = APIRouter(prefix="/api/lifecycle", tags=["lifecycle"])


def _privileged(event: LifecycleEvent) -> bool:
    details = event.details or {}
    if event.event_type in ("access_granted", "access_removed"):
        return bool(details.get("privileged"))
    if event.event_type == "leaver":
        return bool(details.get("held_privileged"))
    return False


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


@router.get("/events", response_model=LifecycleEventList)
async def list_events(
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
    event_type: str | None = Query(default=None),
    source_id: int | None = Query(default=None),
    identity_id: int | None = Query(default=None),
    from_: str | None = Query(default=None, alias="from"),
    to: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> LifecycleEventList:
    """The global event log with filters; reviewers are scoped to their own identity."""
    query = select(LifecycleEvent)
    count_query = select(func.count()).select_from(LifecycleEvent)

    if user.role not in ("admin", "auditor"):
        mine = await actor_identity_id(db, user)
        query = query.where(LifecycleEvent.identity_id == mine)
        count_query = count_query.where(LifecycleEvent.identity_id == mine)
    elif identity_id is not None:
        query = query.where(LifecycleEvent.identity_id == identity_id)
        count_query = count_query.where(LifecycleEvent.identity_id == identity_id)
    if event_type is not None:
        query = query.where(LifecycleEvent.event_type == event_type)
        count_query = count_query.where(LifecycleEvent.event_type == event_type)
    if source_id is not None:
        query = query.where(LifecycleEvent.source_id == source_id)
        count_query = count_query.where(LifecycleEvent.source_id == source_id)
    if from_ is not None:
        start = _parse_date(from_)
        if start is not None:
            query = query.where(LifecycleEvent.occurred_at >= start)
            count_query = count_query.where(LifecycleEvent.occurred_at >= start)
    if to is not None:
        end = _parse_date(to)
        if end is not None:
            query = query.where(LifecycleEvent.occurred_at <= end)
            count_query = count_query.where(LifecycleEvent.occurred_at <= end)

    total = int(await db.scalar(count_query) or 0)
    rows = (
        (
            await db.execute(
                query.order_by(LifecycleEvent.occurred_at.desc(), LifecycleEvent.id.desc())
                .limit(limit)
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )

    identity_ids = {event.identity_id for event in rows}
    source_ids = {event.source_id for event in rows if event.source_id is not None}
    identities: dict[int, Identity] = {}
    sources: dict[int, str] = {}
    if identity_ids:
        identities = {
            row.id: row
            for row in (await db.execute(select(Identity).where(Identity.id.in_(identity_ids))))
            .scalars()
            .all()
        }
    if source_ids:
        sources = {
            int(row.id): row.name
            for row in (await db.execute(select(DataSource).where(DataSource.id.in_(source_ids))))
            .scalars()
            .all()
        }

    items = [
        LifecycleEventOut(
            id=event.id,
            event_type=event.event_type,
            identity_id=event.identity_id,
            identity_name=(
                (
                    identities[event.identity_id].display_name
                    or identities[event.identity_id].username
                )
                if event.identity_id in identities
                else None
            ),
            username=identities[event.identity_id].username
            if event.identity_id in identities
            else None,
            source_id=event.source_id,
            source_name=sources.get(event.source_id),
            account_id=event.account_id,
            entitlement_id=event.entitlement_id,
            privileged=_privileged(event),
            details=event.details or {},
            occurred_at=event.occurred_at,
        )
        for event in rows
    ]
    return LifecycleEventList(items=items, total=total)
