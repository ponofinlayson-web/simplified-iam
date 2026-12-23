"""Audit log endpoints: list, verify chain, CSV export."""

from __future__ import annotations

import csv
import io
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import ReadUser
from app.db import get_db
from app.models.audit import AuditEntry
from app.schemas.domain import AuditEntryOut, AuditList, AuditVerify
from app.services.audit_service import canonical_json, verify_chain

router = APIRouter(prefix="/api/audit", tags=["audit"])


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


@router.get("", response_model=AuditList)
async def list_audit(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
    action: str | None = Query(default=None),
    actor: str | None = Query(default=None),
    entity_type: str | None = Query(default=None),
    entity_id: str | None = Query(default=None),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    limit: int = Query(default=25, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> AuditList:
    """Filter the append-only audit log."""
    query = select(AuditEntry)
    if action:
        query = query.where(AuditEntry.action.ilike(f"%{action}%"))
    if actor:
        query = query.where(AuditEntry.actor.ilike(f"%{actor}%"))
    if entity_type:
        query = query.where(AuditEntry.entity_type == entity_type)
    if entity_id:
        query = query.where(AuditEntry.entity_id == entity_id)
    if (start := _parse_date(date_from)) is not None:
        query = query.where(AuditEntry.created_at >= start)
    if (end := _parse_date(date_to)) is not None:
        query = query.where(AuditEntry.created_at <= end)
    total = len((await db.execute(query)).scalars().all())
    rows = (
        (await db.execute(query.order_by(AuditEntry.id.desc()).limit(limit).offset(offset)))
        .scalars()
        .all()
    )
    return AuditList(items=[AuditEntryOut.model_validate(row) for row in rows], total=total)


@router.get("/verify", response_model=AuditVerify)
async def verify_audit_chain(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> AuditVerify:
    """Walk the hash chain and report the first tampered row, if any."""
    result = await verify_chain(db)
    return AuditVerify(**result)


@router.get("/export")
async def export_audit(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> Response:
    """Stream the audit log as CSV."""
    rows = (await db.execute(select(AuditEntry).order_by(AuditEntry.id.asc()))).scalars().all()
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "id",
            "created_at",
            "actor",
            "action",
            "entity_type",
            "entity_id",
            "details",
            "prev_hash",
            "hash",
        ]
    )
    for row in rows:
        writer.writerow(
            [
                row.id,
                row.created_at.isoformat() if row.created_at else "",
                row.actor,
                row.action,
                row.entity_type,
                row.entity_id,
                canonical_json(row.details or {}),
                row.prev_hash,
                row.hash,
            ]
        )
    return Response(
        content=buffer.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=audit-log.csv"},
    )
