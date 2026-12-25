"""Pattern suggestions: recorded, pending, accepted or dismissed — never applied silently."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.catalog import (
    CatalogRole,
    CatalogSettings,
    CatalogVendor,
    EntitlementCatalogLink,
)
from app.models.entitlement import Entitlement


def _role_vendor_enabled():
    """The linked role's vendor is enabled (correlated subquery; join-free so it composes)."""
    return func.coalesce(
        select(CatalogVendor.enabled)
        .where(CatalogVendor.code == CatalogRole.vendor_code)
        .scalar_subquery(),
        False,
    ).is_(True)


async def record_suggestion(
    db: AsyncSession,
    entitlement: Entitlement,
    role: CatalogRole,
    *,
    confidence: float,
    actor: str = "system",
) -> EntitlementCatalogLink:
    """Store (or refresh) a pattern suggestion. It has no privilege effect until accepted."""
    link = await db.get(EntitlementCatalogLink, entitlement.id)
    if link is None:
        link = EntitlementCatalogLink(entitlement_id=entitlement.id)
        db.add(link)
    link.catalog_role_id = role.id
    link.link_method = "pattern"
    link.confidence = float(confidence)
    link.created_by = actor or "system"
    link.dismissed = False
    await db.flush()
    return link


async def delete_link(db: AsyncSession, entitlement_id: int) -> None:
    """Remove a link row entirely."""
    link = await db.get(EntitlementCatalogLink, entitlement_id)
    if link is not None:
        await db.delete(link)
        await db.flush()


async def pending_suggestions(
    db: AsyncSession,
    *,
    source_id: int | None = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[EntitlementCatalogLink], int]:
    """Suggestions that are not dismissed and not yet promoted to a real link.

    Suggestions for roles of disabled vendors stay stored (dormant) but are not listed.
    """
    query = (
        select(EntitlementCatalogLink)
        .join(Entitlement, Entitlement.id == EntitlementCatalogLink.entitlement_id)
        .join(CatalogRole, CatalogRole.id == EntitlementCatalogLink.catalog_role_id)
        .where(
            EntitlementCatalogLink.link_method == "pattern",
            EntitlementCatalogLink.dismissed.is_(False),
            CatalogRole.retired_at.is_(None),
            _role_vendor_enabled(),
        )
    )
    if source_id is not None:
        query = query.where(Entitlement.source_id == source_id)
    total = len((await db.execute(query)).scalars().all())
    rows = (await db.execute(query.order_by(EntitlementCatalogLink.entitlement_id))).scalars().all()
    return rows[offset : offset + limit], total


async def accept_suggestion(
    db: AsyncSession,
    link: EntitlementCatalogLink,
    *,
    actor: str = "system",
) -> None:
    """Promote a suggestion to a real link with full effects.

    The link becomes ``manual`` (an admin applied it); the audit entry keeps the pattern
    confidence so the decision trail shows where the candidate came from.
    """
    from app.services.catalog.effects import link_entitlement

    entitlement = await db.get(Entitlement, link.entitlement_id)
    role = await db.get(CatalogRole, link.catalog_role_id)
    if entitlement is None or role is None:  # pragma: no cover - defensive
        return
    confidence = link.confidence
    await link_entitlement(
        db,
        entitlement,
        role,
        method="manual",
        confidence=confidence,
        actor=actor,
        extra_audit={"accepted_from": "pattern", "suggestion_confidence": confidence},
    )


async def settings_row(db: AsyncSession) -> CatalogSettings:
    """The catalog settings singleton (created on first use)."""
    from app.services.catalog.linker import get_settings

    return await get_settings(db)


__all__ = [
    "accept_suggestion",
    "delete_link",
    "pending_suggestions",
    "record_suggestion",
    "settings_row",
]
