"""Catalog write endpoints: links, overrides, settings, reload, CSV (admin only).

Split from ``catalog.py`` to keep each router under 400 lines.
"""

from __future__ import annotations

import csv
import io
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.audit import append_audit
from app.core.auth import AdminUser, ReadUser
from app.db import get_db
from app.models.catalog import (
    CatalogMeta,
    CatalogRole,
    CatalogRoleOverride,
    CatalogVendor,
    EntitlementCatalogLink,
)
from app.models.entitlement import Entitlement
from app.models.mixins import utcnow
from app.models.source import DataSource
from app.schemas.catalog import (
    CatalogAutoLinkIn,
    CatalogLinkIn,
    CatalogOverrideIn,
    CatalogReloadOut,
    CatalogSettingsIn,
    CatalogSettingsOut,
    effective_privileged,
)
from app.services.catalog import queries
from app.services.catalog.effects import link_entitlement, unlink_entitlement
from app.services.catalog.linker import apply_auto_links, get_settings
from app.services.catalog.loader import ensure_seeded, reload_catalog
from app.services.catalog.suggestions import accept_suggestion

router = APIRouter(prefix="/api/catalog", tags=["catalog"])


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    return (
        forwarded.split(",")[0].strip()
        if forwarded
        else (request.client.host if request.client else "unknown")
    )


async def _entitlement_or_404(db: AsyncSession, entitlement_id: int) -> Entitlement:
    entitlement = await db.get(Entitlement, entitlement_id)
    if entitlement is None:
        raise HTTPException(status_code=404, detail="Entitlement not found")
    return entitlement


async def _role_or_404(db: AsyncSession, role_id: int) -> CatalogRole:
    role = await queries.role_detail(db, role_id)
    if role is None:
        raise HTTPException(status_code=404, detail="Catalog role not found")
    return role


@router.post("/links")
async def create_link(
    payload: CatalogLinkIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: AdminUser,
) -> dict[str, Any]:
    """Manually link an entitlement to a catalog role (applies the effects)."""
    entitlement = await _entitlement_or_404(db, payload.entitlement_id)
    role = await _role_or_404(db, payload.catalog_role_id)
    link = await link_entitlement(
        db,
        entitlement,
        role,
        method="manual",
        confidence=1.0,
        actor=user.username,
        audit=True,
        ip_address=_client_ip(request),
    )
    await db.commit()
    return {
        "entitlement_id": link.entitlement_id,
        "catalog_role_id": link.catalog_role_id,
        "link_method": link.link_method,
        "privileged": effective_privileged(role),
    }


@router.delete("/links/{entitlement_id}")
async def delete_link(
    entitlement_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: AdminUser,
) -> dict[str, Any]:
    """Unlink; a pattern suggestion is remembered as dismissed instead of deleted."""
    entitlement = await _entitlement_or_404(db, entitlement_id)
    link = await db.get(EntitlementCatalogLink, entitlement_id)
    if link is None:
        raise HTTPException(status_code=404, detail="No link for this entitlement")
    await unlink_entitlement(
        db, entitlement, actor=user.username, audit=True, ip_address=_client_ip(request)
    )
    await db.commit()
    return {"entitlement_id": entitlement_id, "unlinked": True}


@router.post("/links/{entitlement_id}/accept")
async def accept_link(
    entitlement_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: AdminUser,
) -> dict[str, Any]:
    """Accept a pending pattern suggestion (promotes it to a real link)."""
    await _entitlement_or_404(db, entitlement_id)
    link = await db.get(EntitlementCatalogLink, entitlement_id)
    if link is None or link.link_method != "pattern":
        raise HTTPException(status_code=404, detail="No pending suggestion for this entitlement")
    await accept_suggestion(db, link, actor=user.username)
    await db.commit()
    return {"entitlement_id": entitlement_id, "accepted": True}


@router.post("/auto-link")
async def auto_link(
    payload: CatalogAutoLinkIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: AdminUser,
) -> dict[str, Any]:
    """Preview (``dry_run``) or apply auto-links for one source (or all when 0)."""
    source = None
    if payload.source_id:
        source = await db.get(DataSource, payload.source_id)
        if source is None:
            raise HTTPException(status_code=404, detail="Source not found")
    settings = await get_settings(db)
    stats = await apply_auto_links(
        db,
        source=source,
        dry_run=payload.dry_run,
        actor=user.username,
        audit=not payload.dry_run,
        sync_privileged=settings.sync_privileged,
    )
    if not payload.dry_run:
        await append_audit(
            db,
            actor=user.username,
            action="catalog.apply",
            entity_type="source",
            entity_id=payload.source_id or 0,
            details={"source_id": payload.source_id or None, "mode": "manual", **stats},
            ip_address=_client_ip(request),
        )
        await db.commit()
    return {"dry_run": payload.dry_run, **stats}


@router.put("/roles/{role_id}/override")
async def set_override(
    role_id: int,
    payload: CatalogOverrideIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: AdminUser,
) -> dict[str, Any]:
    """Set (``privileged`` true/false) or clear (``null``) the tenant override of a role."""
    role = await _role_or_404(db, role_id)
    if payload.privileged is None:
        existing = await db.get(CatalogRoleOverride, role.id)
        if existing is not None:
            await db.delete(existing)
            await db.flush()
        effective = bool(role.privileged)
        action_detail = {"cleared": True}
    else:
        override = await db.get(CatalogRoleOverride, role.id)
        if override is None:
            override = CatalogRoleOverride(catalog_role_id=role.id)
            db.add(override)
        override.privileged = payload.privileged
        override.notes = payload.notes
        override.updated_by = user.username
        override.updated_at = utcnow()
        await db.flush()
        effective = payload.privileged
        action_detail = {"privileged": payload.privileged, "notes": payload.notes}
    await append_audit(
        db,
        actor=user.username,
        action="catalog.override",
        entity_type="catalog_role",
        entity_id=role.id,
        details={
            "role": role.name,
            "vendor": role.vendor_code,
            "shipped": bool(role.privileged),
            "effective": effective,
            **action_detail,
        },
        ip_address=_client_ip(request),
    )
    await db.commit()
    return {
        "catalog_role_id": role.id,
        "shipped_privileged": bool(role.privileged),
        "effective_privileged": effective,
    }


@router.get("/settings", response_model=CatalogSettingsOut)
async def read_settings(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> CatalogSettingsOut:
    """Catalog settings (auditors may read; only admins write)."""
    settings = await get_settings(db)
    await db.commit()
    return CatalogSettingsOut(
        auto_link_enabled=settings.auto_link_enabled,
        sync_privileged=settings.sync_privileged,
        naming_patterns=dict(settings.naming_patterns or {}),
        updated_at=settings.updated_at,
    )


@router.put("/settings", response_model=CatalogSettingsOut)
async def update_settings(
    payload: CatalogSettingsIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: AdminUser,
) -> CatalogSettingsOut:
    """Update catalog settings (naming patterns are per connector type)."""
    settings = await get_settings(db)
    before = {
        "auto_link_enabled": settings.auto_link_enabled,
        "sync_privileged": settings.sync_privileged,
        "naming_patterns": dict(settings.naming_patterns or {}),
    }
    if payload.auto_link_enabled is not None:
        settings.auto_link_enabled = payload.auto_link_enabled
    if payload.sync_privileged is not None:
        settings.sync_privileged = payload.sync_privileged
    if payload.naming_patterns is not None:
        settings.naming_patterns = {
            key: list(value) for key, value in payload.naming_patterns.items()
        }
    settings.updated_at = utcnow()
    await db.flush()
    await append_audit(
        db,
        actor=user.username,
        action="catalog.settings",
        entity_type="catalog_settings",
        entity_id=1,
        details={
            "before": before,
            "after": {
                "auto_link_enabled": settings.auto_link_enabled,
                "sync_privileged": settings.sync_privileged,
                "naming_patterns": dict(settings.naming_patterns or {}),
            },
        },
        ip_address=_client_ip(request),
    )
    await db.commit()
    return CatalogSettingsOut(
        auto_link_enabled=settings.auto_link_enabled,
        sync_privileged=settings.sync_privileged,
        naming_patterns=dict(settings.naming_patterns or {}),
        updated_at=settings.updated_at,
    )


@router.post("/reload", response_model=CatalogReloadOut)
async def reload(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: AdminUser,
) -> CatalogReloadOut:
    """Re-run the loader from the shipped files and return the diff summary."""
    await ensure_seeded(db)
    result = await reload_catalog(db, actor=user.username)
    await append_audit(
        db,
        actor=user.username,
        action="catalog.reload",
        entity_type="catalog",
        entity_id=1,
        details={
            "created": result.created,
            "updated": result.updated,
            "retired": result.retired,
            "unchanged": result.unchanged,
            "role_count": result.role_count,
        },
        ip_address=_client_ip(request),
    )
    await db.commit()
    return CatalogReloadOut(
        loaded=True,
        version=str((await db.get(CatalogMeta, 1)).version),
        role_count=result.role_count,
        created=result.created,
        updated=result.updated,
        retired=result.retired,
        unchanged=result.unchanged,
        vendors=result.vendors,
    )


@router.get("/export.csv")
async def export_csv(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> Response:
    """CSV of the catalog (admin and auditor)."""
    await ensure_seeded(db)
    rows = (
        await db.execute(
            select(CatalogRole, CatalogVendor)
            .join(CatalogVendor, CatalogVendor.code == CatalogRole.vendor_code)
            .options(selectinload(CatalogRole.override))
            .order_by(CatalogVendor.vendor, CatalogRole.name)
        )
    ).all()
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(
        [
            "vendor",
            "product",
            "role",
            "key",
            "category",
            "tier",
            "privileged",
            "effective_privileged",
            "basis",
            "detail",
            "default",
            "retired",
            "source_url",
        ]
    )
    for role, vendor in rows:
        writer.writerow(
            [
                vendor.vendor,
                vendor.product,
                role.name,
                role.key,
                role.category,
                role.tier,
                "true" if role.privileged else "false",
                "true" if effective_privileged(role) else "false",
                role.privileged_basis or "",
                (role.privileged_detail or role.rationale or "").replace("\n", " "),
                "true" if role.is_default else "false",
                "true" if role.retired_at else "false",
                role.source_url,
            ]
        )
    return Response(
        content=buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=role-catalog.csv"},
    )


__all__ = ["router"]
