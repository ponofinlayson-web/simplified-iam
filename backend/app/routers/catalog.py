"""Catalog API: browse, detail, suggestions (read side). Writes live in catalog_admin."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import CurrentUser
from app.db import get_db
from app.models.catalog import CatalogMeta, CatalogRole, CatalogVendor
from app.models.entitlement import Entitlement
from app.models.source import DataSource
from app.schemas.catalog import (
    CatalogMetaOut,
    CatalogRoleDetail,
    CatalogRoleList,
    CatalogRoleListOut,
    CatalogRoleOverrideOut,
    CatalogSuggestion,
    CatalogVendorListOut,
    CatalogVendorOut,
    LinkedEntitlement,
    effective_privileged,
)
from app.services.catalog import queries
from app.services.catalog.linker import candidates_for
from app.services.catalog.loader import ensure_seeded
from app.services.catalog.privilege import rules_document
from app.services.catalog.suggestions import pending_suggestions

router = APIRouter(prefix="/api/catalog", tags=["catalog"])


@router.get("/vendors", response_model=CatalogVendorListOut)
async def list_vendors(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: CurrentUser,
) -> CatalogVendorListOut:
    """Vendor cards with role and privileged counts."""
    rows, total = await queries.vendors(db)
    return CatalogVendorListOut(
        items=[CatalogVendorOut.model_validate(row) for row in rows], total=total
    )


@router.get("/meta", response_model=CatalogMetaOut)
async def get_meta(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: CurrentUser,
) -> CatalogMetaOut:
    """Which catalog build is loaded."""
    await ensure_seeded(db)
    meta = await db.get(CatalogMeta, 1)
    if meta is None:  # pragma: no cover - ensure_seeded always writes it
        raise HTTPException(status_code=404, detail="Catalog not loaded")
    return CatalogMetaOut(
        version=meta.version, loaded_at=meta.loaded_at, role_count=meta.role_count
    )


@router.get("/rules")
async def get_rules(_: CurrentUser) -> dict[str, Any]:
    """The visible sensitive-action rule set behind the Entra privileged flag."""
    return rules_document()


@router.get("/roles", response_model=CatalogRoleListOut)
async def list_roles(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: CurrentUser,
    vendor: str | None = Query(default=None),
    privileged: bool | None = Query(default=None),
    tier: str | None = Query(default=None),
    category: str | None = Query(default=None),
    q: str | None = Query(default=None),
    origin: str | None = Query(default=None, pattern=r"^(native|custom)$"),
    include_retired: bool = Query(default=False),
    limit: int = Query(default=25, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> CatalogRoleListOut:
    """Paginated, filtered catalog roles (privileged is the *effective* flag).

    Roles of disabled vendors are never listed: a disabled vendor is not part of the environment.
    """
    rows, total = await queries.roles(
        db,
        vendor=vendor,
        privileged=privileged,
        tier=tier,
        category=category,
        q=q,
        origin=origin,
        include_retired=include_retired,
        limit=limit,
        offset=offset,
    )
    items = [
        CatalogRoleList.from_role(
            role,
            vendor=CatalogVendorOut.model_validate(vendor_row) if vendor_row else None,
            privileged=effective_privileged(role),
            linked_count=linked,
        )
        for role, vendor_row, linked in rows
    ]
    return CatalogRoleListOut(items=items, total=total)


async def _role_or_404(db: AsyncSession, role_id: int) -> CatalogRole:
    role = await queries.role_detail(db, role_id)
    if role is None:
        raise HTTPException(status_code=404, detail="Catalog role not found")
    return role


@router.get("/roles/{role_id}", response_model=CatalogRoleDetail)
async def get_role(
    role_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: CurrentUser,
) -> CatalogRoleDetail:
    """Full role record: actions, override, linked entitlements."""
    role = await _role_or_404(db, role_id)
    vendor = await db.get(CatalogVendor, role.vendor_code)
    linked, _total = await queries.linked_entitlements(db, role.id, limit=200)
    return CatalogRoleDetail(
        id=role.id,
        vendor_code=role.vendor_code,
        vendor=vendor.vendor if vendor else None,
        product=vendor.product if vendor else None,
        reviewed_at=vendor.reviewed_at if vendor else None,
        docs_url=vendor.docs_url if vendor else None,
        name=role.name,
        category=role.category,
        tier=role.tier,  # type: ignore[arg-type]
        privileged=effective_privileged(role),
        privileged_basis=role.privileged_basis,  # type: ignore[arg-type]
        privileged_detail=role.privileged_detail,
        rationale=role.rationale,
        is_default=role.is_default,
        linked_count=len([item for item in linked if not item["dismissed"]]),
        origin=role.origin or "native",
        key=role.key,
        description=role.description,
        summary=role.summary,
        source_url=role.source_url,
        attributes=dict(role.attributes or {}),
        actions=list(role.actions or []),
        retired=role.retired_at is not None,
        override=(
            CatalogRoleOverrideOut(
                privileged=role.override.privileged,
                notes=role.override.notes,
                updated_by=role.override.updated_by,
                updated_at=role.override.updated_at,
            )
            if role.override is not None
            else None
        ),
        linked=[LinkedEntitlement(**item) for item in linked],
    )


@router.get("/roles/{role_id}/entitlements")
async def role_entitlements(
    role_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: CurrentUser,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """Entitlements linked to one catalog role."""
    await _role_or_404(db, role_id)
    items, total = await queries.linked_entitlements(db, role_id, limit=limit, offset=offset)
    return {"items": items, "total": total}


@router.get("/suggest", response_model=list[CatalogSuggestion])
async def suggest(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: CurrentUser,
    entitlement_id: int = Query(),
) -> list[CatalogSuggestion]:
    """Ranked catalog-role candidates for one entitlement."""
    entitlement = await db.get(Entitlement, entitlement_id)
    if entitlement is None:
        raise HTTPException(status_code=404, detail="Entitlement not found")
    source = await db.get(DataSource, entitlement.source_id)
    out: list[CatalogSuggestion] = []
    for candidate in await candidates_for(db, entitlement, source):
        vendor = await db.get(CatalogVendor, candidate.role.vendor_code)
        out.append(
            CatalogSuggestion(
                role_id=candidate.role.id,
                vendor_code=candidate.role.vendor_code,
                vendor=vendor.vendor if vendor else None,
                product=vendor.product if vendor else None,
                role_name=candidate.role.name,
                confidence=candidate.confidence,
                reason=candidate.reason,
                method=candidate.method,
                privileged=effective_privileged(candidate.role),
            )
        )
    return out


@router.get("/suggestions")
async def list_suggestions(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: CurrentUser,
    source_id: int | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """Pending pattern suggestions (preview before apply)."""
    rows, total = await pending_suggestions(db, source_id=source_id, limit=limit, offset=offset)
    items = []
    for link in rows:
        entitlement = await db.get(Entitlement, link.entitlement_id)
        role = await db.get(CatalogRole, link.catalog_role_id)
        source = await db.get(DataSource, entitlement.source_id) if entitlement else None
        items.append(
            {
                "entitlement_id": link.entitlement_id,
                "entitlement_name": entitlement.name if entitlement else "",
                "source_id": entitlement.source_id if entitlement else None,
                "source_name": source.name if source else None,
                "catalog_role_id": link.catalog_role_id,
                "role_name": role.name if role else "",
                "vendor_code": role.vendor_code if role else "",
                "privileged": effective_privileged(role) if role else False,
                "confidence": link.confidence,
            }
        )
    return {"items": items, "total": total}


__all__ = ["router"]
