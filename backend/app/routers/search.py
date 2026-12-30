"""Global search endpoint: one grouped, RBAC-scoped result set."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import CurrentUser
from app.db import get_db
from app.schemas.ui import SearchOut
from app.services import search as search_service

router = APIRouter(prefix="/api/search", tags=["search"])


@router.get("", response_model=SearchOut)
async def global_search(
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
    q: str = Query(default="", max_length=200),
    limit: int = Query(default=5, ge=1, le=20),
) -> SearchOut:
    """Grouped search across identities, accounts, entitlements, sources, access profiles,
    campaigns, catalog roles and requests — scoped exactly like each group's list endpoint."""
    query = (q or "").strip()
    if not query:
        return SearchOut()
    return SearchOut(**await search_service.search(db, user, query, limit=limit))
