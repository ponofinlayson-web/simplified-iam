"""Saved views: per-user list state on the core list pages."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.core.auth import CurrentUser
from app.db import get_db
from app.models.saved_view import SavedView
from app.schemas.ui import SavedViewIn, SavedViewOut, SavedViewUpdate

router = APIRouter(prefix="/api/saved-views", tags=["saved-views"])


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    return (
        forwarded.split(",")[0].strip()
        if forwarded
        else (request.client.host if request.client else "unknown")
    )


async def _own_or_admin(db: AsyncSession, user: CurrentUser, view_id: int) -> SavedView:
    """The view when the caller owns it (admins may manage any for support)."""
    view = await db.get(SavedView, view_id)
    if view is None:
        raise HTTPException(status_code=404, detail="Saved view not found")
    if user.role != "admin" and view.user_id != user.id:
        raise HTTPException(status_code=403, detail="You can only manage your own saved views")
    return view


@router.get("", response_model=list[SavedViewOut])
async def list_saved_views(
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
    page: str | None = Query(default=None),
    all: bool = Query(default=False),
) -> list[SavedViewOut]:
    """The caller's saved views (admin may pass ``all=true`` to read everyone's for support)."""
    query = select(SavedView)
    if user.role == "admin" and all:
        pass
    else:
        query = query.where(SavedView.user_id == user.id)
    if page:
        query = query.where(SavedView.page == page)
    rows = (
        (await db.execute(query.order_by(SavedView.is_default.desc(), SavedView.created_at.desc())))
        .scalars()
        .all()
    )
    return [SavedViewOut.model_validate(row) for row in rows]


@router.post("", response_model=SavedViewOut, status_code=201)
async def create_saved_view(
    payload: SavedViewIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
) -> SavedViewOut:
    """Save the current filter/column/sort state under a name (unique per user + page)."""
    clash = await db.scalar(
        select(SavedView.id).where(
            SavedView.user_id == user.id,
            SavedView.page == payload.page,
            SavedView.name == payload.name,
        )
    )
    if clash is not None:
        raise HTTPException(status_code=409, detail="A saved view with this name already exists")
    if payload.is_default:
        await _clear_default(db, user.id, payload.page)
    view = SavedView(
        user_id=user.id,
        page=payload.page,
        name=payload.name,
        filters=payload.filters,
        columns=payload.columns,
        sort=payload.sort,
        is_default=payload.is_default,
    )
    db.add(view)
    await db.flush()
    await append_audit(
        db,
        actor=user.username,
        action="saved_view.create",
        entity_type="saved_view",
        entity_id=view.id,
        details={"page": view.page, "name": view.name},
        ip_address=_client_ip(request),
    )
    await db.commit()
    await db.refresh(view)
    return SavedViewOut.model_validate(view)


async def _clear_default(db: AsyncSession, user_id: int, page: str) -> None:
    """At most one default view per (user, page)."""
    rows = (
        (
            await db.execute(
                select(SavedView).where(SavedView.user_id == user_id, SavedView.page == page)
            )
        )
        .scalars()
        .all()
    )
    for row in rows:
        row.is_default = False


@router.put("/{view_id}", response_model=SavedViewOut)
async def update_saved_view(
    view_id: int,
    payload: SavedViewUpdate,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
) -> SavedViewOut:
    """Rename a saved view and/or set it as the default for its page."""
    view = await _own_or_admin(db, user, view_id)
    changes: dict[str, object] = {}
    if payload.name is not None:
        clash = await db.scalar(
            select(SavedView.id).where(
                SavedView.user_id == view.user_id,
                SavedView.page == view.page,
                SavedView.name == payload.name,
                SavedView.id != view.id,
            )
        )
        if clash is not None:
            raise HTTPException(
                status_code=409, detail="A saved view with this name already exists"
            )
        view.name = payload.name
        changes["name"] = payload.name
    if payload.is_default is True:
        await _clear_default(db, view.user_id, view.page)
        view.is_default = True
        changes["is_default"] = True
    elif payload.is_default is False:
        view.is_default = False
        changes["is_default"] = False
    await append_audit(
        db,
        actor=user.username,
        action="saved_view.update",
        entity_type="saved_view",
        entity_id=view.id,
        details={"page": view.page, "name": view.name, "changes": changes},
        ip_address=_client_ip(request),
    )
    await db.commit()
    await db.refresh(view)
    return SavedViewOut.model_validate(view)


@router.delete("/{view_id}", status_code=204)
async def delete_saved_view(
    view_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
) -> None:
    """Delete a saved view (the owner, or an admin for support)."""
    view = await _own_or_admin(db, user, view_id)
    await append_audit(
        db,
        actor=user.username,
        action="saved_view.delete",
        entity_type="saved_view",
        entity_id=view.id,
        details={"page": view.page, "name": view.name},
        ip_address=_client_ip(request),
    )
    await db.delete(view)
    await db.commit()
