"""Sync run history endpoints (global and per source)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import ReadUser
from app.db import get_db
from app.models.sync import SyncRun
from app.schemas.domain import SyncRunList, SyncRunOut

router = APIRouter(prefix="/api/syncs", tags=["syncs"])


@router.get("", response_model=SyncRunList)
async def list_sync_runs(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
    source_id: int | None = Query(default=None),
    status: str | None = Query(default=None),
    limit: int = Query(default=25, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> SyncRunList:
    """List sync runs, newest first."""
    from sqlalchemy import func, select

    query = select(SyncRun)
    count_query = select(func.count()).select_from(SyncRun)
    if source_id is not None:
        query = query.where(SyncRun.source_id == source_id)
        count_query = count_query.where(SyncRun.source_id == source_id)
    if status:
        query = query.where(SyncRun.status == status)
        count_query = count_query.where(SyncRun.status == status)
    total = int(await db.scalar(count_query) or 0)
    rows = (
        (await db.execute(query.order_by(SyncRun.id.desc()).limit(limit).offset(offset)))
        .scalars()
        .all()
    )
    return SyncRunList(items=[_out(row) for row in rows], total=total)


def _out(run: SyncRun) -> SyncRunOut:
    payload = SyncRunOut.model_validate(run)
    return payload


@router.get("/{run_id}", response_model=SyncRunOut)
async def get_sync_run(
    run_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> SyncRunOut:
    """Return one sync run, including logs."""
    run = await db.get(SyncRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Sync run not found")
    return _out(run)
