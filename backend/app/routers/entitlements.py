"""Entitlement endpoints: list, detail, privilege toggle, holders, CSV export."""

from __future__ import annotations

import csv
import io
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy import func, not_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.core.auth import AdminUser, ReadUser
from app.db import get_db
from app.models.account import Account
from app.models.catalog import CatalogRole, EntitlementCatalogLink
from app.models.entitlement import Entitlement
from app.schemas.catalog import CatalogLinkSummary
from app.schemas.domain import (
    EntitlementList,
    EntitlementOut,
    EntitlementUpdate,
    Holder,
    WhoHasEntry,
)
from app.services import who_has as who_has_service
from app.services.catalog.queries import (
    dormant_link_exists_clause,
    effective_entitlement_privileged,
    link_summaries,
)

router = APIRouter(prefix="/api/entitlements", tags=["entitlements"])


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    return (
        forwarded.split(",")[0].strip()
        if forwarded
        else (request.client.host if request.client else "unknown")
    )


def _with_catalog(
    row: Entitlement,
    holders: int,
    catalog: CatalogLinkSummary | None,
    *,
    dormant: bool = False,
) -> EntitlementOut:
    data = EntitlementOut.model_validate(row).model_dump()
    data["holder_count"] = holders
    data["catalog"] = catalog
    # The stored flag is reported as not privileged while its only evidence is a dormant link.
    data["effective_privileged"] = bool(row.is_privileged) and not dormant
    data["privileged_source"] = "catalog" if catalog and catalog.privileged else "entitlement"
    return EntitlementOut(**data)


async def _dormant_ids(db: AsyncSession, ids: list[int]) -> set[int]:
    """Ids of the entitlements whose privilege rests on a dormant (disabled/retired) link."""
    if not ids:
        return set()
    rows = (
        (
            await db.execute(
                select(Entitlement.id).where(Entitlement.id.in_(ids), dormant_link_exists_clause())
            )
        )
        .scalars()
        .all()
    )
    return set(rows)


async def _holders(db: AsyncSession, entitlement_id: int) -> int:
    return int(
        await db.scalar(
            select(func.count())
            .select_from(Account)
            .where(Account.entitlements.any(Entitlement.id == entitlement_id))
        )
        or 0
    )


async def _out(db: AsyncSession, row: Entitlement) -> EntitlementOut:
    summaries = await link_summaries(db, [row.id])
    dormant = await _dormant_ids(db, [row.id])
    return _with_catalog(
        row, await _holders(db, row.id), summaries.get(row.id), dormant=row.id in dormant
    )


@router.get("", response_model=EntitlementList)
async def list_entitlements(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
    source_id: int | None = Query(default=None),
    entitlement_type: str | None = Query(default=None),
    privileged: bool | None = Query(default=None),
    q: str | None = Query(default=None),
    vendor_role: str | None = Query(default=None),
    limit: int = Query(default=25, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> EntitlementList:
    """List entitlements with filters (``vendor_role`` = linked catalog vendor code)."""
    query = select(Entitlement)
    if source_id is not None:
        query = query.where(Entitlement.source_id == source_id)
    if entitlement_type:
        query = query.where(Entitlement.entitlement_type == entitlement_type)
    if privileged is not None:
        criterion = effective_entitlement_privileged()
        query = query.where(criterion if privileged else not_(criterion))
    if vendor_role:
        linked_ids = (
            select(EntitlementCatalogLink.entitlement_id)
            .join(CatalogRole, CatalogRole.id == EntitlementCatalogLink.catalog_role_id)
            .where(
                CatalogRole.vendor_code == vendor_role,
                EntitlementCatalogLink.dismissed.is_(False),
                CatalogRole.retired_at.is_(None),
            )
        )
        query = query.where(Entitlement.id.in_(linked_ids))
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
    summaries = await link_summaries(db, [row.id for row in rows])
    dormant = await _dormant_ids(db, [row.id for row in rows])
    items = [
        _with_catalog(
            row, await _holders(db, row.id), summaries.get(row.id), dormant=row.id in dormant
        )
        for row in rows
    ]
    return EntitlementList(items=items, total=total)


@router.get("/stats")
async def entitlement_stats(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> dict[str, Any]:
    """Aggregate entitlement statistics (privileged = effective, dormant catalog links excluded)."""
    total = int(await db.scalar(select(func.count()).select_from(Entitlement)) or 0)
    privileged = int(
        await db.scalar(
            select(func.count()).select_from(Entitlement).where(effective_entitlement_privileged())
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


def _entitlements_to_csv(rows: list[Entitlement], holders: dict[int, int]) -> str:
    """Render selected entitlements as CSV (the bulk-export evidence format)."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        ["id", "source_id", "name", "display_name", "entitlement_type", "privileged", "holders"]
    )
    for row in rows:
        writer.writerow(
            [
                row.id,
                row.source_id,
                row.name,
                row.display_name or "",
                row.entitlement_type,
                "true" if row.is_privileged else "false",
                holders.get(row.id, 0),
            ]
        )
    return buffer.getvalue()


@router.get("/export.csv", response_model=None)
async def export_entitlements_csv(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
    ids: str = Query(default=""),
) -> PlainTextResponse:
    """CSV export of the selected entitlements (``ids`` = comma-separated entitlement ids)."""
    id_list = [int(part) for part in ids.split(",") if part.strip()]
    rows: list[Entitlement] = []
    if id_list:
        rows = (
            (await db.execute(select(Entitlement).where(Entitlement.id.in_(id_list))))
            .scalars()
            .all()
        )
    holders = {row.id: await _holders(db, row.id) for row in rows}
    return PlainTextResponse(
        _entitlements_to_csv(rows, holders),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="entitlements.csv"'},
    )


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
    # Phase P: ``owner_identity_id: null`` clears the owner; other fields keep the
    # not-sent vs sent-as-null distinction (only owner fields may be explicitly null).
    clearing_owner = "owner_identity_id" in data and data["owner_identity_id"] is None
    for field, value in data.items():
        if value is not None or (field == "owner_identity_id" and clearing_owner):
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


@router.get("/{entitlement_id}/who-has-access", response_model=list[WhoHasEntry])
async def who_has_access(
    entitlement_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> list[WhoHasEntry]:
    """Phase P "who has this access?": every holder of the entitlement and how they hold it.

    Rows carry ``via`` — ``direct`` (account), ``profile`` (assigned access profile) or
    ``role`` (a granted access request whose profile includes the entitlement).
    """
    entitlement = await db.get(Entitlement, entitlement_id)
    if entitlement is None:
        raise HTTPException(status_code=404, detail="Entitlement not found")
    holders = await who_has_service.who_has_entitlement(db, entitlement_id)
    return [
        WhoHasEntry(
            identity_id=row.identity_id,
            username=row.username,
            display_name=row.display_name,
            email=row.email,
            lifecycle_state=row.lifecycle_state,
            via=row.via,
            account_id=row.account_id,
            account_name=row.account_name,
            profile_id=row.profile_id,
            profile_name=row.profile_name,
            request_id=row.request_id,
            granted_at=row.granted_at,
        )
        for row in holders
    ]
