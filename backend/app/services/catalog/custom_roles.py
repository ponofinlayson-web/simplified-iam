"""Custom roles: tenant-defined roles that live inside a vendor, with the native attributes.

Custom rows are the tenant's own data. The loader never touches them (``_mark_retired`` only
looks at native rows), so they survive every reload. They take part in linking, overrides,
classification and reviews exactly like native roles, and go dormant with their vendor when
the vendor is disabled.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.models.catalog import CatalogRole, CatalogVendor, EntitlementCatalogLink
from app.models.entitlement import Entitlement
from app.models.mixins import utcnow
from app.schemas.catalog import CatalogCustomRoleIn
from app.services.catalog.loader import ensure_seeded


class CustomRoleError(ValueError):
    """A custom-role request was refused (the router maps ``status`` to an HTTP code)."""

    def __init__(self, detail: str, *, status: int) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status = status


def slugify(name: str) -> str:
    """Lowercase slug from a role name: the editable default for a custom role's key."""
    text = unicodedata.normalize("NFKC", name or "").strip().lower()
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return text[:120] or "role"


def _role_dict(role: CatalogRole) -> dict[str, Any]:
    """A custom role as the API returns it (the same shape as a native role payload)."""
    return {
        "id": role.id,
        "vendor_code": role.vendor_code,
        "key": role.key,
        "origin": role.origin,
        "name": role.name,
        "description": role.description,
        "summary": role.summary,
        "category": role.category,
        "tier": role.tier,
        "privileged": bool(role.privileged),
        "privileged_basis": role.privileged_basis,
        "privileged_detail": role.privileged_detail,
        "rationale": role.rationale,
        "is_default": role.is_default,
        "source_url": role.source_url,
        "attributes": dict(role.attributes or {}),
        "actions": list(role.actions or []),
        "retired": role.retired_at is not None,
        "created_by": role.created_by,
        "created_at": role.created_at.isoformat() if role.created_at else None,
        "updated_at": role.updated_at.isoformat() if role.updated_at else None,
    }


async def get_role(db: AsyncSession, role_id: int) -> CatalogRole | None:
    """One catalog role by id, whatever its origin (native or custom)."""
    return await db.get(CatalogRole, role_id)


async def create_custom_role(
    db: AsyncSession,
    code: str,
    payload: CatalogCustomRoleIn,
    *,
    actor: str = "system",
    ip_address: str | None = None,
) -> dict[str, Any]:
    """Create a custom role in an enabled vendor. Returns the role payload."""
    await ensure_seeded(db)
    vendor = await db.get(CatalogVendor, code)
    if vendor is None:
        raise CustomRoleError("Vendor not found", status=404)
    if not vendor.enabled:
        raise CustomRoleError("vendor_disabled", status=400)
    key = (payload.key or slugify(payload.name)).strip()
    existing = await db.scalar(
        select(CatalogRole.id).where(CatalogRole.vendor_code == code, CatalogRole.key == key)
    )
    if existing is not None:
        raise CustomRoleError(f"A role with key {key!r} already exists in {code}", status=409)
    if await _name_taken(db, code, payload.name):
        raise CustomRoleError(f"A role named {payload.name!r} already exists in {code}", status=409)
    role = CatalogRole(
        vendor_code=code,
        key=key,
        origin="custom",
        name=payload.name.strip(),
        description=payload.description.strip(),
        summary=(payload.summary or "").strip() or None,
        category=payload.category,
        tier=payload.tier,
        privileged=payload.privileged,
        privileged_basis="custom",
        privileged_detail=(payload.privileged_detail or "").strip() or None,
        rationale=(payload.rationale or "").strip() or None,
        is_default=payload.is_default,
        source_url=(payload.source_url or "").strip(),
        attributes=dict(payload.attributes),
        actions=[],
        created_by=actor or "system",
        created_at=utcnow(),
        updated_at=utcnow(),
    )
    db.add(role)
    await db.flush()
    await append_audit(
        db,
        actor=actor or "system",
        action="catalog.custom_role_created",
        entity_type="catalog_role",
        entity_id=role.id,
        details={"vendor": code, "key": role.key, "name": role.name, "privileged": role.privileged},
        ip_address=ip_address,
    )
    return _role_dict(role)


async def update_custom_role(
    db: AsyncSession,
    role_id: int,
    payload: CatalogCustomRoleIn,
    *,
    actor: str = "system",
    ip_address: str | None = None,
) -> dict[str, Any]:
    """Replace a custom role's editable fields (native roles are read-only → 403)."""
    role = await get_role(db, role_id)
    if role is None:
        raise CustomRoleError("Catalog role not found", status=404)
    if role.origin != "custom":
        raise CustomRoleError("native_role_read_only", status=403)
    new_key = (payload.key or role.key).strip()
    clash = await db.scalar(
        select(CatalogRole.id).where(
            CatalogRole.vendor_code == role.vendor_code,
            CatalogRole.key == new_key,
            CatalogRole.id != role.id,
        )
    )
    if clash is not None:
        raise CustomRoleError(
            f"A role with key {new_key!r} already exists in {role.vendor_code}", status=409
        )
    if await _name_taken(db, role.vendor_code, payload.name, exclude_id=role.id):
        raise CustomRoleError(
            f"A role named {payload.name!r} already exists in {role.vendor_code}", status=409
        )
    role.key = new_key
    role.name = payload.name.strip()
    role.description = payload.description.strip()
    role.summary = (payload.summary or "").strip() or None
    role.category = payload.category
    role.tier = payload.tier
    role.privileged = payload.privileged
    role.privileged_basis = "custom"
    role.privileged_detail = (payload.privileged_detail or "").strip() or None
    role.rationale = (payload.rationale or "").strip() or None
    role.is_default = payload.is_default
    role.source_url = (payload.source_url or "").strip()
    role.attributes = dict(payload.attributes)
    role.updated_at = utcnow()
    await db.flush()
    await append_audit(
        db,
        actor=actor or "system",
        action="catalog.custom_role_updated",
        entity_type="catalog_role",
        entity_id=role.id,
        details={
            "vendor": role.vendor_code,
            "key": role.key,
            "name": role.name,
            "privileged": role.privileged,
        },
        ip_address=ip_address,
    )
    return _role_dict(role)


async def delete_custom_role(
    db: AsyncSession,
    role_id: int,
    *,
    actor: str = "system",
    ip_address: str | None = None,
) -> dict[str, Any]:
    """Delete a custom role; its links cascade. Native roles are read-only (403)."""
    role = await get_role(db, role_id)
    if role is None:
        raise CustomRoleError("Catalog role not found", status=404)
    if role.origin != "custom":
        raise CustomRoleError("native_role_read_only", status=403)
    links_removed = int(
        await db.scalar(
            select(func.count())
            .select_from(EntitlementCatalogLink)
            .where(EntitlementCatalogLink.catalog_role_id == role.id)
        )
        or 0
    )
    role_id, vendor_code, name, role_key = role.id, role.vendor_code, role.name, role.key
    # Links and overrides cascade from the row; a copied ``catalog_role_key`` on the entitlement
    # would otherwise keep naming a role that no longer exists.
    entitlement_ids = (
        (
            await db.execute(
                select(EntitlementCatalogLink.entitlement_id).where(
                    EntitlementCatalogLink.catalog_role_id == role_id
                )
            )
        )
        .scalars()
        .all()
    )
    for entitlement_id in entitlement_ids:
        entitlement = await db.get(Entitlement, entitlement_id)
        if entitlement is None:
            continue
        attributes = dict(entitlement.attributes or {})
        if attributes.get("catalog_role_key") == f"{vendor_code}/{role_key}":
            attributes.pop("catalog_role_key", None)
            entitlement.attributes = attributes
    await db.delete(role)
    await db.flush()
    await append_audit(
        db,
        actor=actor or "system",
        action="catalog.custom_role_deleted",
        entity_type="catalog_role",
        entity_id=role_id,
        details={"vendor": vendor_code, "name": name, "links_removed": links_removed},
        ip_address=ip_address,
    )
    return {"deleted": True, "links_removed": links_removed}


async def _name_taken(
    db: AsyncSession, code: str, name: str, *, exclude_id: int | None = None
) -> bool:
    """True when the vendor already has a role with this (case-insensitive) name."""
    query = select(CatalogRole.id).where(
        CatalogRole.vendor_code == code, func.lower(CatalogRole.name) == name.strip().lower()
    )
    if exclude_id is not None:
        query = query.where(CatalogRole.id != exclude_id)
    return await db.scalar(query) is not None


__all__ = [
    "CustomRoleError",
    "create_custom_role",
    "delete_custom_role",
    "get_role",
    "slugify",
    "update_custom_role",
]
