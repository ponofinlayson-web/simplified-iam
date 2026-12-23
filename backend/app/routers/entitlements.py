"""Entitlement endpoints: list, detail, privilege toggle, holders."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.core.auth import AdminUser, ReadUser
from app.db import get_db
from app.models.account import Account
from app.models.entitlement import Entitlement
from app.schemas.domain import EntitlementList, EntitlementOut, EntitlementUpdate, Holder

router = APIRouter(prefix="/api/entitlements", tags=["entitlements"])


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    return (
        forwarded.split(",")[0].strip()
        if forwarded
        else (request.client.host if request.client else "unknown")
    )


async def _out(db: AsyncSession, row: Entitlement) -> EntitlementOut:
    holders = int(
        await db.scalar(
            select(func.count())
            .select_from(Account)
            .where(Account.entitlements.any(Entitlement.id == row.id))
        )
        or 0
    )
    data = EntitlementOut.model_validate(row).model_dump()
    data["holder_count"] = holders
    return EntitlementOut(**data)


@router.get("", response_model=EntitlementList)
async def list_entitlements(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
    source_id: int | None = Query(default=None),
    entitlement_type: str | None = Query(default=None),
    privileged: bool | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int = Query(default=25, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> EntitlementList:
    """List entitlements with filters."""
    query = select(Entitlement)
    if source_id is not None:
        query = query.where(Entitlement.source_id == source_id)
    if entitlement_type:
        query = query.where(Entitlement.entitlement_type == entitlement_type)
    if privileged is not None:
        query = query.where(Entitlement.is_privileged.is_(privileged))
    if q:
        query = query.where(
            Entitlement.name.ilike(f"%{q}%") | Entitlement.display_name.ilike(f"%{q}%")
        )
    total = int(await db.scalar(select(func.count()).select_from(query.subquery())) or 0)
    rows = (
        (await db.execute(query.order_by(Entitlement.name).limit(limit).offset(offset)))
        .scalars()
        .all()
    )
    return EntitlementList(items=[await _out(db, row) for row in rows], total=total)


@router.get("/stats")
async def entitlement_stats(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> dict[str, Any]:
    """Aggregate entitlement statistics."""
    total = int(await db.scalar(select(func.count()).select_from(Entitlement)) or 0)
    privileged = int(
        await db.scalar(
            select(func.count()).select_from(Entitlement).where(Entitlement.is_privileged)
        )
        or 0
    )
    by_type: dict[str, int] = {}
    for entitlement_type, count in (
        await db.execute(
            select(Entitlement.entitlement_type, func.count())
            .group_by(Entitlement.entitlement_type)
            .order_by(Entitlement.entitlement_type)
        )
    ).all():
        by_type[entitlement_type] = int(count)
    return {"total": total, "privileged": privileged, "by_type": by_type}


@router.get("/{entitlement_id}", response_model=EntitlementOut)
async def get_entitlement(
    entitlement_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> EntitlementOut:
    """Return one entitlement."""
    row = await db.get(Entitlement, entitlement_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Entitlement not found")
    return await _out(db, row)


@router.put("/{entitlement_id}", response_model=EntitlementOut)
async def update_entitlement(
    entitlement_id: int,
    payload: EntitlementUpdate,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> EntitlementOut:
    """Update an entitlement (including the privileged flag)."""
    row = await db.get(Entitlement, entitlement_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Entitlement not found")
    data = payload.model_dump(exclude_unset=True)
    changes: dict[str, Any] = {}
    for field, value in data.items():
        if value is not None:
            setattr(row, field, value)
            changes[field] = value
    await append_audit(
        db,
        actor=admin.username,
        action="entitlement.update",
        entity_type="entitlement",
        entity_id=row.id,
        details={"name": row.name, "changes": changes},
        ip_address=_client_ip(request),
    )
    await db.commit()
    await db.refresh(row)
    return await _out(db, row)


@router.get("/{entitlement_id}/holders", response_model=list[Holder])
async def entitlement_holders(
    entitlement_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
    limit: int = Query(default=100, ge=1, le=500),
) -> list[Holder]:
    """List accounts (and their identities) holding an entitlement."""
    entitlement = await db.get(Entitlement, entitlement_id)
    if entitlement is None:
        raise HTTPException(status_code=404, detail="Entitlement not found")
    rows = (
        (
            await db.execute(
                select(Account)
                .where(Account.entitlements.any(Entitlement.id == entitlement_id))
                .order_by(Account.native_id)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return [Holder.model_validate(row) for row in rows]
