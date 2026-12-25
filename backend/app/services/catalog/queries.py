"""Read-side queries for the catalog: vendors, roles, detail, entitlements, suggestions."""

from __future__ import annotations

from typing import Any

from sqlalchemy import ColumnElement, and_, func, not_, or_, select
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


def active_role_clause() -> ColumnElement[bool]:
    """A catalog role is *active* when it is not retired and its vendor is enabled.

    This single criterion is reused by every read surface (lists, suggestions, links,
    classification, exports), so a disabled vendor is excluded everywhere at once and without
    a re-sync. ``enabled`` is nullable only until the loader's first seed; a vendor that has
    never been seeded has no roles either, so ``IS TRUE`` is the safe reading.
    """
    vendor_enabled = (
        select(CatalogVendor.enabled)
        .where(CatalogVendor.code == CatalogRole.vendor_code)
        # The outer query may itself join ``CatalogVendor`` (CSV export); correlation must only
        # ever remove ``CatalogRole`` from the inner FROM, never the vendor table.
        .correlate(CatalogRole)
    )
    return (CatalogRole.retired_at.is_(None)) & func.coalesce(
        vendor_enabled.scalar_subquery(), False
    ).is_(True)


def vendor_is_enabled_clause(vendor_alias: CatalogVendor) -> ColumnElement[bool]:
    """``vendor.enabled`` for an explicit vendor alias (joins)."""
    return func.coalesce(vendor_alias.enabled, False).is_(True)


def dormant_link_exists_clause() -> ColumnElement[bool]:
    """True for an entitlement whose stored privilege rests on a *dormant* catalog link.

    Sync never raises ``is_privileged`` itself; the catalog link does (and never lowers it).
    So an entitlement is "unclassified" while its only evidence is a link to a role that is
    retired or belongs to a disabled vendor. Computed at read time: no re-sync is needed.
    """
    dormant_link = (
        select(EntitlementCatalogLink.entitlement_id)
        .join(CatalogRole, CatalogRole.id == EntitlementCatalogLink.catalog_role_id)
        .outerjoin(CatalogVendor, CatalogVendor.code == CatalogRole.vendor_code)
        .where(
            EntitlementCatalogLink.entitlement_id == Entitlement.id,
            EntitlementCatalogLink.dismissed.is_(False),
            or_(
                CatalogRole.retired_at.is_not(None),
                func.coalesce(CatalogVendor.enabled, False).is_(False),
            ),
        )
        # Only the enclosing query's ``Entitlement`` row is in scope; never auto-correlate
        # away the link/role/vendor FROM clauses when the outer query has none of them.
        .correlate(Entitlement)
    )
    return select(dormant_link.exists()).scalar_subquery()


def effective_entitlement_privileged() -> ColumnElement[bool]:
    """``is_privileged`` minus a privilege that rests only on a dormant catalog link."""
    return and_(Entitlement.is_privileged.is_(True), not_(dormant_link_exists_clause()))


async def enabled_vendor_codes_async(db: AsyncSession) -> list[str]:
    """Codes of the vendors a tenant has enabled."""
    rows = (
        (
            await db.execute(
                select(CatalogVendor.code).where(
                    func.coalesce(CatalogVendor.enabled, False).is_(True)
                )
            )
        )
        .scalars()
        .all()
    )
    return list(rows)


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


def _effective_active_expr():
    """Effective flag, forced to false while the role's vendor is disabled.

    Privileged inheritance is computed at read time: an entitlement linked to a role of a
    disabled vendor is unclassified until the vendor is enabled again, with no re-sync.
    """
    return func.case((_vendor_enabled_expr(), _effective_expr()), else_=False)


def _vendor_enabled_expr():
    return func.coalesce(
        select(CatalogVendor.enabled)
        .where(CatalogVendor.code == CatalogRole.vendor_code)
        .scalar_subquery(),
        False,
    ).is_(True)


async def roles(
    db: AsyncSession,
    *,
    vendor: str | None = None,
    privileged: bool | None = None,
    tier: str | None = None,
    category: str | None = None,
    q: str | None = None,
    origin: str | None = None,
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
    # A disabled vendor is not part of the environment: its roles never appear in the list.
    query = query.where(func.coalesce(CatalogVendor.enabled, False).is_(True))
    if vendor:
        query = query.where(CatalogRole.vendor_code == vendor)
    if tier:
        query = query.where(CatalogRole.tier == tier)
    if category:
        query = query.where(CatalogRole.category == category)
    if origin:
        query = query.where(CatalogRole.origin == origin)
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
    """One role with its override, vendor and links preloaded (``None`` for a disabled vendor)."""
    await ensure_seeded(db)
    return await db.scalar(
        select(CatalogRole)
        .where(CatalogRole.id == role_id, active_role_clause())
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
    """The role linked to an entitlement (effective flag applies; disabled vendors excluded)."""
    link = await db.get(EntitlementCatalogLink, entitlement.id)
    if link is None or link.dismissed:
        return None, link
    role = await db.scalar(
        select(CatalogRole)
        .where(CatalogRole.id == link.catalog_role_id, active_role_clause())
        .options(selectinload(CatalogRole.override))
    )
    return role, link


async def role_counts_by_privilege(db: AsyncSession) -> dict[str, int]:
    """Counts for the dashboard: privileged roles per enabled vendor."""
    await ensure_seeded(db)
    rows = (
        await db.execute(
            select(CatalogRole.vendor_code, func.count())
            .where(CatalogRole.privileged.is_(True), active_role_clause())
            .group_by(CatalogRole.vendor_code)
        )
    ).all()
    return {code: int(count) for code, count in rows}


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
                CatalogRole.retired_at.is_(None),
                vendor_is_enabled_clause(CatalogVendor),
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


__all__ = [
    "active_role_clause",
    "dormant_link_exists_clause",
    "effective_entitlement_privileged",
    "effective_privileged",
    "enabled_vendor_codes_async",
    "entitlement_catalog",
    "linked_entitlements",
    "role_counts_by_privilege",
    "role_detail",
    "roles",
    "vendor_is_enabled_clause",
    "vendors",
]
