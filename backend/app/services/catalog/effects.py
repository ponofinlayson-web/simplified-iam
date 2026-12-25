"""What a catalog link does to an entitlement, and the sync hook.

A link **never downgrades** ``is_privileged`` and fills an empty description from the vendor
text (prefixed with the vendor/product and suffixed with the source link).
"""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.models.catalog import CatalogRole, EntitlementCatalogLink
from app.models.entitlement import Entitlement
from app.models.source import DataSource
from app.services.catalog.linker import apply_auto_links, get_settings
from app.services.catalog.loader import ensure_seeded
from app.services.catalog.suggestions import delete_link

logger = logging.getLogger("simplified-iam.catalog")


def _description(role: CatalogRole, vendor_name: str, product: str) -> str:
    """Vendor description with attribution and the source link."""
    body = (role.description or "").strip()
    return f"Per {vendor_name} {product}: {body}\n\nSource: {role.source_url}"


async def _vendor_label(db: AsyncSession, role: CatalogRole) -> tuple[str, str]:
    from app.models.catalog import CatalogVendor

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
) -> EntitlementCatalogLink:
    """Create or update the link and apply its effects (never downgrade the flag)."""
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

    if not entitlement.is_privileged and role.privileged:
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

    A catalog failure must never fail the sync: the caller catches and logs. ``sync_privileged``
    off means links are still made but the privilege flag is left alone (audited as such).
    """
    await ensure_seeded(db)
    source = await db.get(DataSource, source_id)
    settings = await get_settings(db)
    stats = await apply_auto_links(db, source=source, actor=actor, audit=True)
    if not settings.sync_privileged and stats["flagged"]:
        # apply_auto_links flagged through link_entitlement; undo only what the setting forbids.
        rows = (
            (
                await db.execute(
                    select(Entitlement).where(
                        Entitlement.source_id == source_id, Entitlement.is_privileged.is_(True)
                    )
                )
            )
            .scalars()
            .all()
        )
        for row in rows:
            link = await db.get(EntitlementCatalogLink, row.id)
            if link is None:
                continue
            role = await db.get(CatalogRole, link.catalog_role_id)
            if role is not None and role.privileged:
                row.is_privileged = False
        stats["flagged"] = 0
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
    "apply_to_source",
    "link_entitlement",
    "unlink_entitlement",
]
