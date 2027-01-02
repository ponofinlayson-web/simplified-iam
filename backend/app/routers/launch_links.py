"""Recorded launch links (Phase Q): deep links into target systems, every launch recorded."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.core.auth import AdminUser, ReadUser
from app.db import get_db
from app.models.integrations import LaunchLink, LaunchLinkLaunch
from app.models.mixins import utcnow
from app.models.user import User
from app.schemas.integrations import LaunchLinkIn, LaunchLinkList, LaunchLinkOut, LaunchResult

router = APIRouter(prefix="/api/launch-links", tags=["launch-links"])


def _client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    return forwarded.split(",")[0].strip() if forwarded else None


def _validate_url(url: str) -> None:
    """Launch URLs open in the *browser* — only the scheme is guarded, never fetched here."""
    if not (url.startswith("https://") or url.startswith("http://")):
        raise HTTPException(status_code=400, detail="url must be http(s)")


def _out(row: LaunchLink) -> LaunchLinkOut:
    return LaunchLinkOut(
        id=row.id,
        name=row.name,
        url=row.url,
        description=row.description,
        source_id=row.source_id,
        enabled=row.enabled,
        created_by=row.created_by,
        launch_count=row.launch_count,
        last_launched_at=row.last_launched_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


async def _load(db: AsyncSession, link_id: int) -> LaunchLink:
    row = await db.get(LaunchLink, link_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Launch link not found")
    return row


@router.get("", response_model=LaunchLinkList)
async def list_links(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
    source_id: int | None = None,
) -> LaunchLinkList:
    query = select(LaunchLink)
    if source_id is not None:
        query = query.where(LaunchLink.source_id == source_id)
    rows = (await db.execute(query.order_by(LaunchLink.id))).scalars().all()
    return LaunchLinkList(items=[_out(row) for row in rows], total=len(rows))


@router.post("", response_model=LaunchLinkOut, status_code=201)
async def create_link(
    payload: LaunchLinkIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> LaunchLinkOut:
    _validate_url(payload.url)
    row = LaunchLink(
        name=payload.name,
        url=payload.url,
        description=payload.description,
        source_id=payload.source_id,
        enabled=payload.enabled,
        created_by=admin.username,
    )
    db.add(row)
    await db.flush()
    await append_audit(
        db,
        actor=admin.username,
        action="launch_link.created",
        entity_type="launch_link",
        entity_id=row.id,
        details={"name": row.name, "url": row.url},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return _out(row)


@router.put("/{link_id}", response_model=LaunchLinkOut)
async def update_link(
    link_id: int,
    payload: LaunchLinkIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> LaunchLinkOut:
    row = await _load(db, link_id)
    _validate_url(payload.url)
    row.name = payload.name
    row.url = payload.url
    row.description = payload.description
    row.source_id = payload.source_id
    row.enabled = payload.enabled
    await append_audit(
        db,
        actor=admin.username,
        action="launch_link.updated",
        entity_type="launch_link",
        entity_id=row.id,
        details={"name": row.name, "url": row.url, "enabled": row.enabled},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return _out(row)


@router.delete("/{link_id}", status_code=204)
async def delete_link(
    link_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> None:
    row = await _load(db, link_id)
    await append_audit(
        db,
        actor=admin.username,
        action="launch_link.deleted",
        entity_type="launch_link",
        entity_id=row.id,
        details={"name": row.name},
        ip_address=_client_ip(request),
    )
    await db.delete(row)
    await db.commit()


@router.post("/{link_id}/launch", response_model=LaunchResult)
async def launch(
    link_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> LaunchResult:
    """Record the launch (who/when/where-from + audited) and hand the URL back to the browser."""
    row = await _load(db, link_id)
    if not row.enabled:
        raise HTTPException(status_code=409, detail="Launch link is disabled")
    identity_id = admin.identity_id
    db.add(
        LaunchLinkLaunch(
            link_id=row.id,
            launched_by=admin.username,
            identity_id=identity_id,
            ip_address=_client_ip(request),
        )
    )
    row.launch_count = int(row.launch_count or 0) + 1
    row.last_launched_at = utcnow()
    await append_audit(
        db,
        actor=admin.username,
        action="launch_link.launched",
        entity_type="launch_link",
        entity_id=row.id,
        details={"name": row.name, "url": row.url, "launch_count": row.launch_count},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return LaunchResult(url=row.url)


@router.get("/{link_id}/launches")
async def list_launches(
    link_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
    limit: int = 50,
    offset: int = 0,
) -> dict:
    """The recorded launches of one link (auditor-visible evidence)."""
    await _load(db, link_id)
    total = int(
        await db.scalar(
            select(func.count())
            .select_from(LaunchLinkLaunch)
            .where(LaunchLinkLaunch.link_id == link_id)
        )
        or 0
    )
    rows = (
        await db.execute(
            select(LaunchLinkLaunch, User.username)
            .outerjoin(User, User.identity_id == LaunchLinkLaunch.identity_id)
            .where(LaunchLinkLaunch.link_id == link_id)
            .order_by(LaunchLinkLaunch.id.desc())
            .limit(min(limit, 200))
            .offset(offset)
        )
    ).all()
    items = [
        {
            "id": launch.id,
            "launched_by": launch.launched_by,
            "identity_id": launch.identity_id,
            "identity_username": username,
            "ip_address": launch.ip_address,
            "created_at": launch.created_at,
        }
        for launch, username in rows
    ]
    return {"items": items, "total": total}
