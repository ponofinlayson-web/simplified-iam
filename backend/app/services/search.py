"""Global search: one grouped, RBAC-scoped result set across the eight entity groups.

Each group is capped at ``limit`` rows and mirrors the scoping of its list endpoint, so search
can never leak more than the corresponding list page would:

- identities: reviewers see themselves + their reports (like ``GET /api/identities``).
- accounts / entitlements / sources / catalog roles: admin + auditor only.
- access profiles: reviewers see active + requestable profiles.
- campaigns: every authenticated role.
- requests: reviewers see their own (recipient / requester); admin + auditor see all.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.access_profile import AccessProfile
from app.models.account import Account
from app.models.campaign import Campaign
from app.models.catalog import CatalogRole
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.models.requests import AccessRequest
from app.models.source import DataSource
from app.models.user import User
from app.schemas.ui import SearchItem
from app.services.requests.common import actor_identity_id

DEFAULT_LIMIT = 5


def _item(item_type: str, item_id: int | str, label: str, href: str) -> SearchItem:
    return SearchItem(type=item_type, id=item_id, label=label, href=href)


def _identity_label(row: Identity) -> str:
    return row.display_name or row.username or f"Identity {row.id}"


async def _search_identities(
    db: AsyncSession, user: User, pattern: str, limit: int
) -> list[SearchItem]:
    query = select(Identity)
    if user.role == "reviewer":
        own = await actor_identity_id(db, user)
        visible = [own] if own is not None else []
        query = query.where(Identity.id.in_(visible) | (Identity.manager_identity_id.in_(visible)))
    query = query.where(
        Identity.username.ilike(pattern)
        | Identity.email.ilike(pattern)
        | Identity.display_name.ilike(pattern)
        | Identity.first_name.ilike(pattern)
        | Identity.last_name.ilike(pattern)
    )
    rows = (await db.execute(query.order_by(Identity.username).limit(limit))).scalars().all()
    return [
        _item("identity", row.id, _identity_label(row), f"/identities/{row.id}") for row in rows
    ]


async def _search_accounts(db: AsyncSession, pattern: str, limit: int) -> list[SearchItem]:
    rows = (
        (
            await db.execute(
                select(Account)
                .where(
                    Account.account_name.ilike(pattern)
                    | Account.email.ilike(pattern)
                    | Account.native_id.ilike(pattern)
                )
                .order_by(Account.native_id)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return [
        _item(
            "account",
            row.id,
            row.account_name or row.native_id or f"Account {row.id}",
            f"/sources/{row.source_id}",
        )
        for row in rows
    ]


async def _search_entitlements(db: AsyncSession, pattern: str, limit: int) -> list[SearchItem]:
    rows = (
        (
            await db.execute(
                select(Entitlement)
                .where(Entitlement.name.ilike(pattern) | Entitlement.display_name.ilike(pattern))
                .order_by(Entitlement.name)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return [
        _item("entitlement", row.id, row.display_name or row.name, "/entitlements") for row in rows
    ]


async def _search_sources(db: AsyncSession, pattern: str, limit: int) -> list[SearchItem]:
    rows = (
        (
            await db.execute(
                select(DataSource)
                .where(DataSource.name.ilike(pattern) | DataSource.description.ilike(pattern))
                .order_by(DataSource.name)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return [_item("source", row.id, row.name, f"/sources/{row.id}") for row in rows]


async def _search_access_profiles(
    db: AsyncSession, user: User, pattern: str, limit: int
) -> list[SearchItem]:
    query = select(AccessProfile).where(
        AccessProfile.name.ilike(pattern) | AccessProfile.description.ilike(pattern)
    )
    if user.role == "reviewer":
        query = query.where(AccessProfile.is_active.is_(True), AccessProfile.requestable.is_(True))
    rows = (await db.execute(query.order_by(AccessProfile.name).limit(limit))).scalars().all()
    return [_item("access_profile", row.id, row.name, "/access-profiles") for row in rows]


async def _search_campaigns(db: AsyncSession, pattern: str, limit: int) -> list[SearchItem]:
    rows = (
        (
            await db.execute(
                select(Campaign)
                .where(Campaign.name.ilike(pattern))
                .order_by(Campaign.id.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return [_item("campaign", row.id, row.name, f"/campaigns/{row.id}") for row in rows]


async def _search_catalog_roles(db: AsyncSession, pattern: str, limit: int) -> list[SearchItem]:
    rows = (
        (
            await db.execute(
                select(CatalogRole)
                .where(
                    CatalogRole.name.ilike(pattern)
                    | CatalogRole.description.ilike(pattern)
                    | CatalogRole.key.ilike(pattern)
                )
                .order_by(CatalogRole.name)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return [_item("catalog_role", row.id, row.name, "/catalog") for row in rows]


async def _search_requests(
    db: AsyncSession, user: User, pattern: str, limit: int
) -> list[SearchItem]:
    privileged = user.role in ("admin", "auditor")
    viewer_identity_id = None if privileged else await actor_identity_id(db, user)
    query = select(AccessRequest)
    conditions: list[Any] = []
    if not privileged:
        mine: list[Any] = []
        if viewer_identity_id is not None:
            mine.append(AccessRequest.identity_id == viewer_identity_id)
        mine.append(AccessRequest.requested_by_user_id == user.id)
        conditions.append(or_(*mine))
    identity_ids = list(
        (
            await db.execute(
                select(Identity.id).where(
                    Identity.username.ilike(pattern)
                    | Identity.display_name.ilike(pattern)
                    | Identity.email.ilike(pattern)
                )
            )
        ).scalars()
    )
    profile_ids = list(
        (
            await db.execute(select(AccessProfile.id).where(AccessProfile.name.ilike(pattern)))
        ).scalars()
    )
    conditions.append(
        or_(
            AccessRequest.identity_id.in_(identity_ids),
            AccessRequest.access_profile_id.in_(profile_ids),
        )
    )
    for condition in conditions:
        query = query.where(condition)
    rows = (await db.execute(query.order_by(AccessRequest.id.desc()).limit(limit))).scalars().all()
    if not rows:
        return []
    id_names: dict[int, str] = {}
    profile_names: dict[int, str] = {}
    ids = [row.identity_id for row in rows]
    profile_ids_rows = [row.access_profile_id for row in rows]
    for identity_id, username, display_name in (
        await db.execute(
            select(Identity.id, Identity.username, Identity.display_name).where(
                Identity.id.in_(ids)
            )
        )
    ).all():
        id_names[int(identity_id)] = display_name or username or str(identity_id)
    for profile_id, name in (
        await db.execute(
            select(AccessProfile.id, AccessProfile.name).where(
                AccessProfile.id.in_(profile_ids_rows)
            )
        )
    ).all():
        profile_names[int(profile_id)] = name
    return [
        _item(
            "request",
            row.id,
            f"Request #{row.id} — {profile_names.get(row.access_profile_id, '?')} for "
            f"{id_names.get(row.identity_id, '?')}",
            f"/requests/{row.id}",
        )
        for row in rows
    ]


async def search(
    db: AsyncSession,
    user: User,
    q: str,
    limit: int = DEFAULT_LIMIT,
) -> dict[str, list[SearchItem]]:
    """Grouped search across all eight entity groups, scoped to the caller."""
    pattern = f"%{q.strip()}%"
    privileged = user.role in ("admin", "auditor")
    identities = await _search_identities(db, user, pattern, limit)
    requests = await _search_requests(db, user, pattern, limit)
    campaigns = await _search_campaigns(db, pattern, limit)
    access_profiles = await _search_access_profiles(db, user, pattern, limit)
    accounts: list[SearchItem] = []
    entitlements: list[SearchItem] = []
    sources: list[SearchItem] = []
    catalog_roles: list[SearchItem] = []
    if privileged:
        accounts = await _search_accounts(db, pattern, limit)
        entitlements = await _search_entitlements(db, pattern, limit)
        sources = await _search_sources(db, pattern, limit)
        catalog_roles = await _search_catalog_roles(db, pattern, limit)
    return {
        "identities": identities,
        "accounts": accounts,
        "entitlements": entitlements,
        "sources": sources,
        "access_profiles": access_profiles,
        "campaigns": campaigns,
        "catalog_roles": catalog_roles,
        "requests": requests,
    }
