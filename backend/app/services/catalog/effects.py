"""What a catalog link does to an entitlement, and the sync hook.

A link **never downgrades** ``is_privileged`` and fills an empty description from the vendor
text (prefixed with the vendor/product and suffixed with the source link).
"""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.models.catalog import CatalogRole, CatalogVendor, EntitlementCatalogLink
from app.models.entitlement import Entitlement
from app.models.source import DataSource
from app.schemas.catalog import effective_privileged
from app.services.catalog.linker import apply_auto_links, get_settings
from app.services.catalog.loader import ensure_seeded
from app.services.catalog.queries import active_role_clause
from app.services.catalog.suggestions import delete_link

logger = logging.getLogger("simplified-iam.catalog")


class CatalogRoleInactiveError(ValueError):
    """A link was requested for a role that is retired or belongs to a disabled vendor."""


async def is_role_active(db: AsyncSession, role: CatalogRole) -> bool:
    """True when the role may take part in linking (not retired, vendor enabled)."""
    return (
        await db.scalar(
            select(CatalogRole.id).where(CatalogRole.id == role.id, active_role_clause())
        )
        is not None
    )


def _description(role: CatalogRole, vendor_name: str, product: str) -> str:
    """Vendor description with attribution and the source link."""
    body = (role.description or "").strip()
    return f"Per {vendor_name} {product}: {body}\n\nSource: {role.source_url}"


async def _vendor_label(db: AsyncSession, role: CatalogRole) -> tuple[str, str]:
    vendor = await db.get(CatalogVendor, role.vendor_code)
    if vendor is None:  # pragma: no cover - a role always has its vendor
        return role.vendor_code, ""
    return vendor.vendor, vendor.product


async def link_entitlement(
    db: AsyncSession,
    entitlement: Entitlement,
    role: CatalogRole,
    *,
    method: str = "manual",
    confidence: float = 1.0,
    actor: str = "system",
    audit: bool = True,
    ip_address: str | None = None,
    extra_audit: dict[str, object] | None = None,
    sync_privileged: bool = True,
) -> EntitlementCatalogLink:
    """Create or update the link and apply its effects (never downgrade the flag).

    ``sync_privileged=False`` makes the link without raising the entitlement's privilege flag.
    A role of a disabled vendor cannot be linked: the vendor is not part of the environment.
    """
    if not await is_role_active(db, role):
        raise CatalogRoleInactiveError(
            f"Role {role.name!r} belongs to vendor {role.vendor_code!r}, which is disabled"
        )
    vendor_name, product = await _vendor_label(db, role)
    link = await db.get(EntitlementCatalogLink, entitlement.id)
    if link is None:
        link = EntitlementCatalogLink(entitlement_id=entitlement.id)
        db.add(link)
    link.catalog_role_id = role.id
    link.link_method = method
    link.confidence = float(confidence)
    link.created_by = actor or "system"
    link.dismissed = False
    changed: dict[str, object] = {"link_method": method, "confidence": round(confidence, 2)}
    if extra_audit:
        changed.update(extra_audit)

    # The *effective* flag (tenant override ?? shipped) is what a link applies; never downgrade.
    if sync_privileged and not entitlement.is_privileged and effective_privileged(role):
        entitlement.is_privileged = True
        changed["privileged"] = True
    if not (entitlement.description or "").strip():
        entitlement.description = _description(role, vendor_name, product)
        changed["description"] = "filled"
    attributes = dict(entitlement.attributes or {})
    attributes["catalog_role_key"] = f"{role.vendor_code}/{role.key}"
    entitlement.attributes = attributes
    await db.flush()
    if audit:
        await append_audit(
            db,
            actor=actor or "system",
            action="catalog.link",
            entity_type="entitlement",
            entity_id=entitlement.id,
            details={
                "entitlement": entitlement.name,
                "catalog_role": role.name,
                "catalog_role_id": role.id,
                "vendor": role.vendor_code,
                **changed,
            },
            ip_address=ip_address,
        )
    return link


async def unlink_entitlement(
    db: AsyncSession,
    entitlement: Entitlement,
    *,
    actor: str = "system",
    audit: bool = True,
    ip_address: str | None = None,
) -> None:
    """Remove a link. A pattern suggestion is remembered as dismissed, not deleted."""
    link = await db.get(EntitlementCatalogLink, entitlement.id)
    if link is None:
        return
    role = await db.get(CatalogRole, link.catalog_role_id)
    if link.link_method == "pattern" and not link.dismissed:
        link.dismissed = True
        await db.flush()
        if audit:
            await append_audit(
                db,
                actor=actor or "system",
                action="catalog.unlink",
                entity_type="entitlement",
                entity_id=entitlement.id,
                details={
                    "entitlement": entitlement.name,
                    "catalog_role": role.name if role else None,
                    "dismissed": True,
                },
                ip_address=ip_address,
            )
        return
    await delete_link(db, entitlement.id)
    attributes = dict(entitlement.attributes or {})
    attributes.pop("catalog_role_key", None)
    entitlement.attributes = attributes
    await db.flush()
    if audit:
        await append_audit(
            db,
            actor=actor or "system",
            action="catalog.unlink",
            entity_type="entitlement",
            entity_id=entitlement.id,
            details={
                "entitlement": entitlement.name,
                "catalog_role": role.name if role else None,
                "dismissed": False,
            },
            ip_address=ip_address,
        )


async def apply_to_source(
    db: AsyncSession, source_id: int, *, actor: str = "system"
) -> dict[str, int]:
    """Auto-link + effects for one source after a successful sync.

    A catalog failure must never fail the sync: the caller catches and logs. With
    ``sync_privileged`` off, links are still made but the privilege flag is left untouched.
    """
    await ensure_seeded(db)
    source = await db.get(DataSource, source_id)
    settings = await get_settings(db)
    stats = await apply_auto_links(
        db,
        source=source,
        actor=actor,
        audit=True,
        sync_privileged=settings.sync_privileged,
    )
    await append_audit(
        db,
        actor=actor or "system",
        action="catalog.apply",
        entity_type="source",
        entity_id=source_id,
        details={"source_id": source_id, **stats},
    )
    return stats


__all__ = [
    "CatalogRoleInactiveError",
    "apply_to_source",
    "is_role_active",
    "link_entitlement",
    "unlink_entitlement",
]
