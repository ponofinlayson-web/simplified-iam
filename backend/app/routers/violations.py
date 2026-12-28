"""Violations of separation-of-duties policies (``/api/violations…``)."""

from __future__ import annotations

import csv
import io
import json
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.core.auth import AdminUser, ReadUser
from app.db import get_db
from app.models.identity import Identity
from app.models.mixins import utcnow
from app.models.sod import PolicyViolation, SodPolicy
from app.routers.sod import _client_ip
from app.schemas.sod import (
    ViolationAckIn,
    ViolationList,
    ViolationOut,
    ViolationReopenIn,
)

router = APIRouter(prefix="/api/violations", tags=["violations"])

EXPORT_COLUMNS = [
    "id",
    "policy",
    "severity",
    "enforcement",
    "status",
    "identity",
    "email",
    "department",
    "first_seen_at",
    "last_seen_at",
    "resolved_at",
    "ack_by",
    "ack_note",
    "evidence",
]

# ---- violations ----------------------------------------------------------------------------------


async def violations_page(
    db: AsyncSession,
    *,
    policy_id: int | None = None,
    identity_id: int | None = None,
    status: str | None = None,
    severity: str | None = None,
    q: str | None = None,
    limit: int = 200,
    offset: int = 0,
) -> ViolationList:
    filters = []
    if policy_id is not None:
        filters.append(PolicyViolation.policy_id == policy_id)
    if identity_id is not None:
        filters.append(PolicyViolation.identity_id == identity_id)
    if status:
        wanted = [part.strip() for part in status.split(",") if part.strip()]
        filters.append(PolicyViolation.status.in_(wanted))
    if severity:
        filters.append(PolicyViolation.severity == severity)
    if q:
        like = f"%{q.strip()}%"
        identity_ids = select(Identity.id).where(
            or_(
                Identity.username.ilike(like),
                Identity.display_name.ilike(like),
                Identity.email.ilike(like),
            )
        )
        policy_ids = select(SodPolicy.id).where(SodPolicy.name.ilike(like))
        filters.append(
            or_(
                PolicyViolation.identity_id.in_(identity_ids),
                PolicyViolation.policy_id.in_(policy_ids),
            )
        )
    base = select(PolicyViolation).where(*filters)
    total = int(await db.scalar(select(func.count()).select_from(base.subquery())) or 0)
    counts = {"open": 0, "acknowledged": 0, "resolved": 0}
    if not status:
        count_rows = await db.execute(
            select(PolicyViolation.status, func.count())
            .where(*filters)
            .group_by(PolicyViolation.status)
        )
        for key, count in count_rows.all():
            if key in counts:
                counts[key] = int(count)
    rows = (
        (
            await db.execute(
                base.order_by(PolicyViolation.last_seen_at.desc(), PolicyViolation.id.desc())
                .limit(limit)
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )
    return ViolationList(items=await violation_rows(db, rows), total=total, counts=counts)


async def violation_rows(db: AsyncSession, rows: list[PolicyViolation]) -> list[ViolationOut]:
    identity_map: dict[int, Identity] = {}
    policy_map: dict[int, SodPolicy] = {}
    identity_ids = {row.identity_id for row in rows}
    policy_ids = {row.policy_id for row in rows}
    if identity_ids:
        for identity in (
            await db.execute(select(Identity).where(Identity.id.in_(list(identity_ids))))
        ).scalars():
            identity_map[identity.id] = identity
    if policy_ids:
        for policy in (
            await db.execute(select(SodPolicy).where(SodPolicy.id.in_(list(policy_ids))))
        ).scalars():
            policy_map[policy.id] = policy
    out = []
    for row in rows:
        identity = identity_map.get(row.identity_id)
        policy = policy_map.get(row.policy_id)
        out.append(
            ViolationOut(
                id=row.id,
                policy_id=row.policy_id,
                policy_name=policy.name if policy else None,
                policy_enforcement=policy.enforcement if policy else None,
                identity_id=row.identity_id,
                identity_name=(identity.display_name or identity.username) if identity else None,
                identity_email=identity.email if identity else None,
                department=identity.department if identity else None,
                evidence=row.evidence or {"side_a": [], "side_b": []},
                severity=row.severity,
                status=row.status,
                ack_note=row.ack_note,
                ack_by=row.ack_by,
                ack_at=row.ack_at,
                ack_until=row.ack_until,
                first_seen_at=row.first_seen_at,
                last_seen_at=row.last_seen_at,
                resolved_at=row.resolved_at,
            )
        )
    return out


@router.get("", response_model=ViolationList)
async def list_violations(
    db: Annotated[AsyncSession, Depends(get_db)],
    user: ReadUser,
    status: str | None = None,
    severity: str | None = None,
    policy_id: int | None = None,
    identity_id: int | None = None,
    q: str | None = None,
    limit: int = Query(200, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> ViolationList:
    return await violations_page(
        db,
        policy_id=policy_id,
        identity_id=identity_id,
        status=status,
        severity=severity,
        q=q,
        limit=limit,
        offset=offset,
    )


@router.post("/acknowledge")
async def acknowledge_violations(
    payload: ViolationAckIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> dict[str, Any]:
    rows = (
        (await db.execute(select(PolicyViolation).where(PolicyViolation.id.in_(payload.ids))))
        .scalars()
        .all()
    )
    if not rows:
        raise HTTPException(status_code=404, detail="No such violations")
    stamp = utcnow()
    for row in rows:
        row.status = "acknowledged"
        row.ack_note = payload.note
        row.ack_by = admin.username
        row.ack_at = stamp
        row.ack_until = payload.until
    await append_audit(
        db,
        actor=admin.username,
        action="violation.acknowledge",
        entity_type="policy_violation",
        entity_id=rows[0].id,
        details={
            "ids": sorted(row.id for row in rows),
            "note": payload.note,
            "until": payload.until.isoformat() if payload.until else None,
        },
        ip_address=_client_ip(request),
    )
    await db.commit()
    return {"ok": True, "acknowledged": len(rows)}


@router.post("/reopen")
async def reopen_violations(
    payload: ViolationReopenIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> dict[str, Any]:
    rows = (
        (await db.execute(select(PolicyViolation).where(PolicyViolation.id.in_(payload.ids))))
        .scalars()
        .all()
    )
    if not rows:
        raise HTTPException(status_code=404, detail="No such violations")
    for row in rows:
        row.status = "open"
        row.ack_note = None
        row.ack_by = None
        row.ack_at = None
        row.ack_until = None
        if payload.reason:
            row.evidence = {**(row.evidence or {}), "reopen_reason": payload.reason}
    await append_audit(
        db,
        actor=admin.username,
        action="violation.reopen",
        entity_type="policy_violation",
        entity_id=rows[0].id,
        details={"ids": sorted(row.id for row in rows), "reason": payload.reason},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return {"ok": True, "reopened": len(rows)}


@router.get("/export.csv")
async def export_violations(
    db: Annotated[AsyncSession, Depends(get_db)],
    user: ReadUser,
    status: str | None = None,
    severity: str | None = None,
    policy_id: int | None = None,
    identity_id: int | None = None,
    q: str | None = None,
) -> StreamingResponse:
    page = await violations_page(
        db,
        policy_id=policy_id,
        identity_id=identity_id,
        status=status,
        severity=severity,
        q=q,
        limit=500,
        offset=0,
    )
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(EXPORT_COLUMNS)
    for item in page.items:
        evidence = (
            item.evidence.model_dump() if hasattr(item.evidence, "model_dump") else item.evidence
        )
        writer.writerow(
            [
                item.id,
                item.policy_name,
                item.severity,
                item.policy_enforcement,
                item.status,
                item.identity_name,
                item.identity_email,
                item.department,
                item.first_seen_at,
                item.last_seen_at,
                item.resolved_at,
                item.ack_by,
                item.ack_note,
                json.dumps(evidence),
            ]
        )
    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="violations.csv"'},
    )
