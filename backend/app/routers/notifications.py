"""In-app notification endpoints behind the bell: inbox, unread count, mark read."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import CurrentUser
from app.db import get_db
from app.schemas.governance import (
    MarkReadIn,
    NotificationInbox,
    UnreadCount,
)
from app.services import policies

router = APIRouter(prefix="/api/notifications", tags=["notifications"])


@router.get("/inbox", response_model=NotificationInbox)
async def inbox(
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
    unread_only: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> Any:
    return await policies.inbox(
        db, user_id=user.id, unread_only=unread_only, limit=limit, offset=offset
    )


@router.get("/unread-count", response_model=UnreadCount)
async def unread_count(db: Annotated[AsyncSession, Depends(get_db)], user: CurrentUser) -> Any:
    return {"unread": (await policies.inbox(db, user_id=user.id, limit=1))["unread"]}


@router.post("/read", response_model=UnreadCount)
async def mark_read(
    payload: MarkReadIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
) -> Any:
    await policies.mark_read(db, user_id=user.id, ids=payload.ids)
    await db.commit()
    return {"unread": (await policies.inbox(db, user_id=user.id, limit=1))["unread"]}
