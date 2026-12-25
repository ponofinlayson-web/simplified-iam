"""Read-side queries for the catalog: vendors, roles, detail, entitlements, suggestions."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.catalog import (
    CatalogRole,
    CatalogRoleOverride,
    CatalogVendor,
    EntitlementCatalogLink,
)
from app.models.entitlement import Entitlement
from app.models.source import DataSource
from app.schemas.catalog import CatalogLinkSummary, effective_privileged
from app.services.catalog.loader import ensure_seeded


async def vendors(db: AsyncSession) -> tuple[list[CatalogVendor], int]:
    """Every vendor, ordered by name."""
    await ensure_seeded(db)
    rows = (
        (await db.execute(select(CatalogVendor).order_by(CatalogVendor.vendor, CatalogVendor.code)))
        .scalars()
        .all()
    )
    return list(rows), len(rows)


def _effective_expr():
    """SQL expression for the effective flag: override ?? shipped."""
    override_flag = select(CatalogRoleOverride.privileged).where(
        CatalogRoleOverride.catalog_role_id == CatalogRole.id
    )
    return func.coalesce(
        override_flag.scalar_subquery(), func.coalesce(CatalogRole.privileged, False)
    )


async def roles(
    db: AsyncSession,
    *,
    vendor: str | None = None,
    privileged: bool | None = None,
    tier: str | None = None,
    category: str | None = None,
    q: str | None = None,
    include_retired: bool = False,
    limit: int = 25,
    offset: int = 0,
) -> tuple[list[tuple[CatalogRole, CatalogVendor | None, int]], int]:
    """Filtered, paginated roles with their vendor and linked-entitlement count."""
    await ensure_seeded(db)
    query = select(CatalogRole).outerjoin(
        CatalogVendor, CatalogVendor.code == CatalogRole.vendor_code
    )
    if not include_retired:
        query = query.where(CatalogRole.retired_at.is_(None))
    if vendor:
        query = query.where(CatalogRole.vendor_code == vendor)
    if tier:
        query = query.where(CatalogRole.tier == tier)
    if category:
        query = query.where(CatalogRole.category == category)
    if privileged is not None:
        query = query.where(_effective_expr().is_(privileged))
    if q:
        needle = f"%{q.strip()}%"
        query = query.where(
            or_(
                CatalogRole.name.ilike(needle),
                CatalogRole.description.ilike(needle),
                CatalogVendor.vendor.ilike(needle),
                CatalogVendor.product.ilike(needle),
            )
        )
    total = int(await db.scalar(select(func.count()).select_from(query.subquery())) or 0)
    # Name hits first (a description mention of "Global Administrator" must not outrank the role).
    order = [CatalogVendor.vendor, CatalogRole.name]
    if q:
        exact = (CatalogRole.name.ilike(q.strip())).desc()
        prefix = CatalogRole.name.ilike(f"{q.strip()}%").desc()
        order = [exact, prefix, *order]
    rows = (
        (
            await db.execute(
                query.options(selectinload(CatalogRole.override))
                .order_by(*order)
                .limit(limit)
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )
    vendors_by_code = {
        row.code: row for row in (await db.execute(select(CatalogVendor))).scalars().all()
    }
    link_counts: dict[int, int] = dict(
        (
            await db.execute(
                select(EntitlementCatalogLink.catalog_role_id, func.count())
                .where(EntitlementCatalogLink.dismissed.is_(False))
                .group_by(EntitlementCatalogLink.catalog_role_id)
            )
        ).all()
    )
    return (
        [(row, vendors_by_code.get(row.vendor_code), link_counts.get(row.id, 0)) for row in rows],
        total,
    )


async def role_detail(db: AsyncSession, role_id: int) -> CatalogRole | None:
    """One role with its override, vendor and links preloaded."""
    await ensure_seeded(db)
    return await db.scalar(
        select(CatalogRole)
        .where(CatalogRole.id == role_id)
        .options(selectinload(CatalogRole.override), selectinload(CatalogRole.vendor_ref))
    )


async def linked_entitlements(
    db: AsyncSession, role_id: int, *, limit: int = 50, offset: int = 0
) -> tuple[list[dict[str, Any]], int]:
    """Entitlements linked to a role, with their source name."""
    query = (
        select(EntitlementCatalogLink, Entitlement, DataSource.name)
        .join(Entitlement, Entitlement.id == EntitlementCatalogLink.entitlement_id)
        .outerjoin(DataSource, DataSource.id == Entitlement.source_id)
        .where(EntitlementCatalogLink.catalog_role_id == role_id)
        .order_by(EntitlementCatalogLink.dismissed, Entitlement.name)
    )
    total = int(await db.scalar(select(func.count()).select_from(query.subquery())) or 0)
    rows = (await db.execute(query.limit(limit).offset(offset))).all()
    items = [
        {
            "id": entitlement.id,
            "name": entitlement.name,
            "source_id": entitlement.source_id,
            "source_name": source_name,
            "is_privileged": entitlement.is_privileged,
            "link_method": link.link_method,
            "confidence": link.confidence,
            "dismissed": link.dismissed,
        }
        for link, entitlement, source_name in rows
    ]
    return items, total


async def entitlement_catalog(
    db: AsyncSession, entitlement: Entitlement
) -> tuple[CatalogRole | None, EntitlementCatalogLink | None]:
    """The role linked to an entitlement (effective flag applies)."""
    link = await db.get(EntitlementCatalogLink, entitlement.id)
    if link is None or link.dismissed:
        return None, link
    role = await db.scalar(
        select(CatalogRole)
        .where(CatalogRole.id == link.catalog_role_id)
        .options(selectinload(CatalogRole.override))
    )
    return role, link


async def role_counts_by_privilege(db: AsyncSession) -> dict[str, int]:
    """Counts for the dashboard: privileged roles per vendor."""
    await ensure_seeded(db)
    rows = (
        await db.execute(
            select(CatalogRole.vendor_code, func.count())
            .where(CatalogRole.privileged.is_(True), CatalogRole.retired_at.is_(None))
            .group_by(CatalogRole.vendor_code)
        )
    ).all()
    return {code: int(count) for code, count in rows}


__all__ = [
    "effective_privileged",
    "entitlement_catalog",
    "linked_entitlements",
    "role_counts_by_privilege",
    "role_detail",
    "roles",
    "vendors",
]


async def link_summaries(
    db: AsyncSession, entitlement_ids: list[int]
) -> dict[int, CatalogLinkSummary]:
    """Catalog summaries for many entitlements in one query (dismissed links excluded)."""
    if not entitlement_ids:
        return {}
    rows = (
        await db.execute(
            select(EntitlementCatalogLink, CatalogRole, CatalogVendor)
            .join(CatalogRole, CatalogRole.id == EntitlementCatalogLink.catalog_role_id)
            .outerjoin(CatalogVendor, CatalogVendor.code == CatalogRole.vendor_code)
            .where(
                EntitlementCatalogLink.entitlement_id.in_(entitlement_ids),
                EntitlementCatalogLink.dismissed.is_(False),
            )
            .options(selectinload(CatalogRole.override))
        )
    ).all()
    out: dict[int, CatalogLinkSummary] = {}
    for link, role, vendor in rows:
        out[link.entitlement_id] = CatalogLinkSummary(
            catalog_role_id=role.id,
            role_name=role.name,
            vendor_code=role.vendor_code,
            vendor=vendor.vendor if vendor else None,
            product=vendor.product if vendor else None,
            privileged=effective_privileged(role),
            privileged_basis=role.privileged_basis,
            link_method=link.link_method,
            confidence=link.confidence,
            description=role.summary or role.description,
            source_url=role.source_url,
        )
    return out
