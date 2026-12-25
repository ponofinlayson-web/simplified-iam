"""Per-vendor enablement: a disabled vendor is dormant, not part of the environment.

Enabling a vendor imports its native roles: the loader has already seeded them (it keeps
upserting shipped data for disabled vendors too), so "importing" means making them active and
running the auto-linker for that vendor's roles so links appear immediately. Disabling keeps
roles, links and overrides untouched; they return unchanged when the vendor is enabled again.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.models.catalog import CatalogMeta, CatalogRole, CatalogVendor, EntitlementCatalogLink
from app.services.catalog.linker import apply_auto_links
from app.services.catalog.loader import ensure_seeded
from app.services.catalog.queries import active_role_clause


class UnknownVendorError(LookupError):
    """The vendor code is not in the catalog."""


def _is_enabled(vendor: CatalogVendor) -> bool:
    return bool(vendor.enabled)


async def get_vendor(db: AsyncSession, code: str) -> CatalogVendor | None:
    """One vendor row by code."""
    await ensure_seeded(db)
    return await db.get(CatalogVendor, code)


async def vendor_out(db: AsyncSession, vendor: CatalogVendor) -> dict[str, Any]:
    """The vendor card as the API returns it (counts are the vendor's own, regardless of state)."""
    return {
        "code": vendor.code,
        "vendor": vendor.vendor,
        "product": vendor.product,
        "role_count": vendor.role_count,
        "privileged_count": vendor.privileged_count,
        "description_license": vendor.description_license,
        "reviewed_at": vendor.reviewed_at,
        "docs_url": vendor.docs_url,
        "enabled": _is_enabled(vendor),
    }


async def refresh_meta_role_count(db: AsyncSession) -> int:
    """``catalog_meta.role_count`` counts the active roles of enabled vendors."""
    count = int(
        await db.scalar(select(func.count()).select_from(CatalogRole).where(active_role_clause()))
        or 0
    )
    meta = await db.get(CatalogMeta, 1)
    if meta is None:
        meta = CatalogMeta(id=1)
        db.add(meta)
    meta.role_count = count
    await db.flush()
    return count


async def set_vendor_enabled(
    db: AsyncSession,
    code: str,
    *,
    enabled: bool,
    actor: str = "system",
    ip_address: str | None = None,
) -> dict[str, Any]:
    """Enable or disable a vendor; idempotent. Returns ``{vendor, result}``.

    Enabling audits ``catalog.vendor_enabled`` with ``{vendor, roles, privileged, links_created}``;
    disabling audits ``catalog.vendor_disabled`` with ``{vendor, roles, dormant_links}``.
    """
    await ensure_seeded(db)
    vendor = await db.get(CatalogVendor, code)
    if vendor is None:
        raise UnknownVendorError(code)

    current = _is_enabled(vendor)
    if current == enabled:
        return {"vendor": await vendor_out(db, vendor), "result": {"changed": False}}

    if enabled:
        vendor.enabled = True
        await db.flush()
        stats = await apply_auto_links(db, vendor_code=code, actor=actor, audit=True)
        links_created = int(stats.get("linked", 0))
        roles = await db.scalar(
            select(func.count())
            .select_from(CatalogRole)
            .where(CatalogRole.vendor_code == code, CatalogRole.retired_at.is_(None))
        )
        privileged = await db.scalar(
            select(func.count())
            .select_from(CatalogRole)
            .where(
                CatalogRole.vendor_code == code,
                CatalogRole.retired_at.is_(None),
                CatalogRole.privileged.is_(True),
            )
        )
        result = {
            "changed": True,
            "roles": int(roles or 0),
            "privileged": int(privileged or 0),
            "links_created": links_created,
        }
        action = "catalog.vendor_enabled"
    else:
        vendor.enabled = False
        await db.flush()
        roles = await db.scalar(
            select(func.count())
            .select_from(CatalogRole)
            .where(CatalogRole.vendor_code == code, CatalogRole.retired_at.is_(None))
        )
        dormant_links = await db.scalar(
            select(func.count())
            .select_from(EntitlementCatalogLink)
            .join(CatalogRole, CatalogRole.id == EntitlementCatalogLink.catalog_role_id)
            .where(
                CatalogRole.vendor_code == code,
                EntitlementCatalogLink.dismissed.is_(False),
            )
        )
        result = {
            "changed": True,
            "roles": int(roles or 0),
            "dormant_links": int(dormant_links or 0),
        }
        action = "catalog.vendor_disabled"

    await refresh_meta_role_count(db)
    await append_audit(
        db,
        actor=actor or "system",
        action=action,
        entity_type="catalog_vendor",
        entity_id=code,
        details={"vendor": code, **{k: v for k, v in result.items() if k != "changed"}},
        ip_address=ip_address,
    )
    await db.flush()
    return {"vendor": await vendor_out(db, vendor), "result": result}


async def vendor_role_counts(db: AsyncSession, code: str) -> tuple[int, int]:
    """``(active native+custom roles, privileged)`` for one vendor."""
    rows = (
        await db.execute(
            select(
                func.count(CatalogRole.id),
                func.count(CatalogRole.id).filter(CatalogRole.privileged.is_(True)),
            ).where(CatalogRole.vendor_code == code, CatalogRole.retired_at.is_(None))
        )
    ).one()
    return int(rows[0] or 0), int(rows[1] or 0)


__all__ = [
    "UnknownVendorError",
    "get_vendor",
    "refresh_meta_role_count",
    "set_vendor_enabled",
    "vendor_out",
    "vendor_role_counts",
]
