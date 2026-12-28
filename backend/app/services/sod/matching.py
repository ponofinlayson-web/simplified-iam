"""Which entitlements a policy side means, and which of them an identity holds.

A side is a list of members. Each member is one of:

- ``{"type": "entitlement", "entitlement_id": 12}`` — one entitlement (``label`` is a cached
  display string);
- ``{"type": "access_profile", "access_profile_id": 3}`` — the profile as a whole: it matches
  when the identity holds **every** entitlement of the profile (Phase E membership semantics);
- ``{"type": "catalog_role", "catalog_key": "vendor/key"}`` — any entitlement linked to that
  role of the shipped catalog.

Effective access ``E(id)`` is the set of entitlement ids held through the identity's **active**
accounts. Nothing is written here.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account, AccountEntitlement
from app.models.catalog import CatalogRole, EntitlementCatalogLink
from app.models.entitlement import Entitlement

MEMBER_TYPES = ("entitlement", "access_profile", "catalog_role")


@dataclass
class SideMember:
    """One member of a side, resolved to the entitlement ids it means."""

    type: str
    ref: str
    label: str
    entitlement_ids: set[int] = field(default_factory=set)
    found: bool = True

    def matches(self, held: set[int]) -> bool:
        """Does this member match on ``held``? A profile needs all of its entitlements."""
        if not self.entitlement_ids:
            return False
        if self.type == "access_profile":
            return self.entitlement_ids <= held
        return bool(self.entitlement_ids & held)


@dataclass
class ResolvedSide:
    """One side of a policy resolved against the database."""

    members: list[SideMember] = field(default_factory=list)
    entitlement_ids: set[int] = field(default_factory=set)
    entitlement_names: dict[int, str] = field(default_factory=dict)
    profile_names: dict[int, str] = field(default_factory=dict)


def parse_side(raw: Any) -> list[dict[str, Any]]:
    """Normalise a stored side (JSON) to a list of member dicts; unknown shapes are dropped."""
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        if str(item.get("type") or "") in MEMBER_TYPES:
            out.append(item)
    return out


def member_ref(member: dict[str, Any]) -> str:
    """A stable text key for one member (``entitlement:12``, ``access_profile:3``,
    ``catalog_role:vendor/key`` or, for a custom role, ``catalog_role_id:7``)."""
    kind = member["type"]
    if kind == "entitlement":
        return f"entitlement:{member.get('entitlement_id')}"
    if kind == "access_profile":
        return f"access_profile:{member.get('access_profile_id')}"
    key = str(member.get("catalog_key") or "")
    if "/" in key:
        return f"catalog_role:{key}"
    return f"catalog_role_id:{member.get('catalog_role_id')}"


def member_label(member: dict[str, Any]) -> str:
    return str(member.get("label") or member_ref(member))


async def effective_access(db: AsyncSession, identity_ids: set[int]) -> dict[int, set[int]]:
    """``E(id)``: entitlement ids held through the identity's **active** accounts."""
    if not identity_ids:
        return {}
    out: dict[int, set[int]] = {identity_id: set() for identity_id in identity_ids}
    ids = list(identity_ids)
    rows = await db.execute(
        select(Account.identity_id, AccountEntitlement.entitlement_id)
        .join(AccountEntitlement, AccountEntitlement.account_id == Account.id)
        .where(Account.identity_id.in_(ids), Account.is_active.is_(True))
    )
    for identity_id, entitlement_id in rows.all():
        out[int(identity_id)].add(int(entitlement_id))
    return out


async def entitlement_names(db: AsyncSession, ids: set[int]) -> dict[int, str]:
    if not ids:
        return {}
    rows = await db.execute(
        select(Entitlement.id, Entitlement.name).where(Entitlement.id.in_(list(ids)))
    )
    return {int(row.id): row.name for row in rows.all()}


async def identity_source_ids(db: AsyncSession, identity_id: int) -> set[int]:
    """The sources the identity has an account on (any state)."""
    rows = await db.execute(select(Account.source_id).where(Account.identity_id == identity_id))
    return {int(row[0]) for row in rows.all()}


async def scope_identities(
    db: AsyncSession, identity_ids: set[int], source_scope: list[int] | None
) -> set[int]:
    """Restrict ``identity_ids`` to those with an account on one of the scoped sources."""
    if not source_scope:
        return identity_ids
    rows = await db.execute(
        select(Account.identity_id).where(
            Account.identity_id.in_(list(identity_ids)),
            Account.source_id.in_([int(source) for source in source_scope]),
        )
    )
    return {int(row[0]) for row in rows.all()}


async def resolve_side(db: AsyncSession, side: list[dict[str, Any]]) -> ResolvedSide:
    """Resolve every member of one side to the entitlement ids it means (≤ 4 queries)."""
    resolved = ResolvedSide()
    by_type: dict[str, list[dict[str, Any]]] = {
        "entitlement": [],
        "access_profile": [],
        "catalog_role": [],
    }
    for member in side:
        by_type[member["type"]].append(member)

    direct: dict[int, list[dict[str, Any]]] = {}
    for member in by_type["entitlement"]:
        try:
            direct.setdefault(int(member["entitlement_id"]), []).append(member)
        except (KeyError, TypeError, ValueError):
            continue
    profiles: dict[int, list[dict[str, Any]]] = {}
    for member in by_type["access_profile"]:
        try:
            profiles.setdefault(int(member["access_profile_id"]), []).append(member)
        except (KeyError, TypeError, ValueError):
            continue
    roles: dict[str, list[dict[str, Any]]] = {}
    role_ids: dict[int, list[dict[str, Any]]] = {}
    for member in by_type["catalog_role"]:
        key = str(member.get("catalog_key") or "")
        try:
            role_id = int(member.get("catalog_role_id")) if member.get("catalog_role_id") else None
        except (TypeError, ValueError):
            role_id = None
        if "/" in key:
            roles.setdefault(key, []).append(member)
        elif role_id is not None:
            role_ids.setdefault(role_id, []).append(member)

    names = await entitlement_names(db, set(direct))
    profile_entitlements: dict[int, set[int]] = {}
    if profiles:
        from app.models.access_profile import AccessProfile, access_profile_entitlements

        rows = await db.execute(
            select(
                access_profile_entitlements.c.access_profile_id,
                access_profile_entitlements.c.entitlement_id,
            ).where(access_profile_entitlements.c.access_profile_id.in_(list(profiles)))
        )
        for profile_id, entitlement_id in rows.all():
            profile_entitlements.setdefault(int(profile_id), set()).add(int(entitlement_id))
        rows = await db.execute(
            select(AccessProfile.id, AccessProfile.name).where(AccessProfile.id.in_(list(profiles)))
        )
        for profile_id, name in rows.all():
            resolved.profile_names[int(profile_id)] = name

    role_entitlements: dict[str, set[int]] = {}
    if roles or role_ids:
        from app.services.catalog.queries import active_role_clause

        query = (
            select(
                CatalogRole.id,
                CatalogRole.vendor_code,
                CatalogRole.key,
                EntitlementCatalogLink.entitlement_id,
            )
            .join(EntitlementCatalogLink, EntitlementCatalogLink.catalog_role_id == CatalogRole.id)
            .where(EntitlementCatalogLink.dismissed.is_(False), active_role_clause())
        )
        for role_id, vendor_code, role_key, entitlement_id in (await db.execute(query)).all():
            role_entitlements.setdefault(f"{vendor_code}/{role_key}", set()).add(
                int(entitlement_id)
            )
            role_entitlements.setdefault(f"#{int(role_id)}", set()).add(int(entitlement_id))

    all_ids = set(direct)
    for ids in profile_entitlements.values():
        all_ids |= ids
    for ids in role_entitlements.values():
        all_ids |= ids
    if all_ids:
        names.update(await entitlement_names(db, all_ids))

    for entitlement_id, members in direct.items():
        for member in members:
            resolved.members.append(
                SideMember(
                    "entitlement",
                    member_ref(member),
                    member_label(member),
                    {entitlement_id} if entitlement_id in names else set(),
                    entitlement_id in names,
                )
            )
    for profile_id, members in profiles.items():
        ids = profile_entitlements.get(profile_id, set())
        for member in members:
            resolved.members.append(
                SideMember(
                    "access_profile",
                    member_ref(member),
                    member_label(member),
                    ids,
                    bool(ids),
                )
            )
    for key, members in roles.items():
        ids = role_entitlements.get(key, set())
        for member in members:
            resolved.members.append(
                SideMember("catalog_role", member_ref(member), member_label(member), ids, bool(ids))
            )
    for role_id, members in role_ids.items():
        ids = role_entitlements.get(f"#{role_id}", set())
        for member in members:
            resolved.members.append(
                SideMember(
                    "catalog_role",
                    f"catalog_role_id:{role_id}",
                    member_label(member),
                    ids,
                    bool(ids),
                )
            )

    # The side's *resolved* entitlements = the union of what its members found (a dangling
    # reference contributes nothing; ``all_ids`` above also held dangling ids for name lookup).
    resolved.entitlement_ids = {
        entitlement_id for member in resolved.members for entitlement_id in member.entitlement_ids
    }
    resolved.entitlement_names = names
    return resolved


def side_hits(held: set[int], side: ResolvedSide) -> dict[int, list[str]]:
    """Which held entitlements this side matches on: ``{entitlement_id: [member labels]}``.

    A profile member contributes all of its entitlements only when every one is held.
    """
    hits: dict[int, list[str]] = {}
    for member in side.members:
        if not member.matches(held):
            continue
        for entitlement_id in member.entitlement_ids & held:
            hits.setdefault(entitlement_id, []).append(member.label)
    return hits
