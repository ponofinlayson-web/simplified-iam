"""Phase P: "who has this access?" — the answer to one entitlement across every grant channel.

An identity can hold an entitlement three ways:

1. **Direct** — one of their accounts holds it (``account_entitlements``).
2. **Profile** — an access profile that includes the entitlement is assigned to them.
3. **Role** — an access request granted them a catalog role whose (linked) entitlement it is;
   while the grant is active — a fulfilled request whose ``expires_at`` is still open (or
   unbounded) counts; ``expires_at`` past means the auto-revoke owns it now.

Every row carries ``via`` (``direct`` / ``profile`` / ``role``), the identity, the account or
profile or request that carries the grant, and whether the identity is inactive (a leaver still
holding access is exactly what this answer exists to surface).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.access_profile import (
    AccessProfile,
    access_profile_entitlements,
    access_profile_identities,
)
from app.models.account import Account, AccountEntitlement
from app.models.business_role import BusinessRole, business_role_access_profiles
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.models.mixins import utcnow
from app.models.requests import AccessRequest
from app.services import business_roles as business_roles_service

# ``via`` values: the channel through which an identity holds the entitlement.
VIA_DIRECT = "direct"
VIA_PROFILE = "profile"
VIA_ROLE = "role"  # a granted access request (request-level role grant)


@dataclass
class AccessHolder:
    """One identity holding the entitlement through one channel."""

    identity_id: int
    username: str
    display_name: str | None
    email: str | None
    lifecycle_state: str
    via: str
    account_id: int | None
    account_name: str | None
    profile_id: int | None
    profile_name: str | None
    request_id: int | None
    granted_at: datetime | None


async def who_has_entitlement(db: AsyncSession, entitlement_id: int) -> list[AccessHolder]:
    """Every identity holding the entitlement, direct or through a profile or granted role."""
    holders: list[AccessHolder] = []
    seen: set[tuple[int, str, int | None]] = set()

    entitlement = await db.get(Entitlement, entitlement_id)
    if entitlement is None:
        return []

    def add(row: AccessHolder) -> None:
        key = (row.identity_id, row.via, row.account_id or row.profile_id or row.request_id)
        if key in seen:
            return
        seen.add(key)
        holders.append(row)

    # Direct: accounts holding the entitlement, joined to their identity.
    direct_rows = (
        await db.execute(
            select(Account, Identity)
            .join(AccountEntitlement, AccountEntitlement.account_id == Account.id)
            .join(Identity, Identity.id == Account.identity_id)
            .where(AccountEntitlement.entitlement_id == entitlement_id)
            .order_by(Identity.id, Account.id)
        )
    ).all()
    for account, identity in direct_rows:
        add(
            AccessHolder(
                identity_id=identity.id,
                username=identity.username,
                display_name=identity.display_name,
                email=identity.email,
                lifecycle_state=identity.lifecycle_state,
                via=VIA_DIRECT,
                account_id=account.id,
                account_name=account.account_name,
                profile_id=None,
                profile_name=None,
                request_id=None,
                granted_at=None,
            )
        )

    # Profile: identities assigned a profile that includes the entitlement.
    profile_rows = (
        await db.execute(
            select(AccessProfile, Identity)
            .join(
                access_profile_entitlements,
                access_profile_entitlements.c.access_profile_id == AccessProfile.id,
            )
            .join(
                access_profile_identities,
                access_profile_identities.c.access_profile_id == AccessProfile.id,
            )
            .join(Identity, Identity.id == access_profile_identities.c.identity_id)
            .where(access_profile_entitlements.c.entitlement_id == entitlement_id)
            .order_by(Identity.id, AccessProfile.id)
        )
    ).all()
    for profile, identity in profile_rows:
        add(
            AccessHolder(
                identity_id=identity.id,
                username=identity.username,
                display_name=identity.display_name,
                email=identity.email,
                lifecycle_state=identity.lifecycle_state,
                via=VIA_PROFILE,
                account_id=None,
                account_name=None,
                profile_id=profile.id,
                profile_name=profile.name,
                request_id=None,
                granted_at=None,
            )
        )

    # Requested grant: a fulfilled access request for a profile that includes the entitlement,
    # whose grant window is still open (or unbounded). ``fulfilled`` is the granted terminal
    # state of REQUEST_STATUSES; a past ``expires_at`` means the auto-revoke has taken over.
    request_rows = (
        await db.execute(
            select(AccessRequest, Identity)
            .join(Identity, Identity.id == AccessRequest.identity_id)
            .join(
                access_profile_entitlements,
                access_profile_entitlements.c.access_profile_id == AccessRequest.access_profile_id,
            )
            .where(
                access_profile_entitlements.c.entitlement_id == entitlement_id,
                AccessRequest.status == "fulfilled",
            )
            .order_by(Identity.id, AccessRequest.id)
        )
    ).all()
    now = utcnow()
    for request, identity in request_rows:
        if request.expires_at is not None and request.expires_at < now:
            continue
        add(
            AccessHolder(
                identity_id=identity.id,
                username=identity.username,
                display_name=identity.display_name,
                email=identity.email,
                lifecycle_state=identity.lifecycle_state,
                via=VIA_ROLE,
                account_id=None,
                account_name=None,
                profile_id=request.access_profile_id,
                profile_name=None,
                request_id=request.id,
                granted_at=request.decided_at or request.approved_at,
            )
        )

    holders.sort(key=lambda row: (row.lifecycle_state == "active", row.username.lower(), row.via))
    return holders


async def who_has_access_profile(db: AsyncSession, profile_id: int) -> list[AccessHolder]:
    """Every identity assigned the profile (the profile's entitlements come with it)."""
    profile = await db.get(AccessProfile, profile_id)
    if profile is None:
        return []
    rows = (
        await db.execute(
            select(Identity)
            .join(
                access_profile_identities,
                access_profile_identities.c.identity_id == Identity.id,
            )
            .where(access_profile_identities.c.access_profile_id == profile_id)
            .order_by(Identity.id)
        )
    ).scalars()
    holders = [
        AccessHolder(
            identity_id=identity.id,
            username=identity.username,
            display_name=identity.display_name,
            email=identity.email,
            lifecycle_state=identity.lifecycle_state,
            via=VIA_PROFILE,
            account_id=None,
            account_name=None,
            profile_id=profile.id,
            profile_name=profile.name,
            request_id=None,
            granted_at=None,
        )
        for identity in rows.all()
    ]
    holders.sort(key=lambda row: (row.lifecycle_state == "active", row.username.lower()))
    return holders


async def who_has_business_role(db: AsyncSession, role_id: int) -> list[AccessHolder]:
    """Every member of the business role with the profile channel that brings them in.

    Membership is the union of manual assignments and the membership rule
    (:func:`business_roles_service.resolve_members`); one row per assigned profile shows
    which profile carries the role's access. Inactive identities are listed first — the
    leaver question this page answers.
    """
    role = await db.get(BusinessRole, role_id)
    if role is None:
        return []
    members = await business_roles_service.resolve_members(db, role)
    profile_ids = (
        (
            await db.execute(
                select(business_role_access_profiles.c.access_profile_id).where(
                    business_role_access_profiles.c.business_role_id == role_id
                )
            )
        )
        .scalars()
        .all()
    )
    profiles: list[AccessProfile | None] = []
    if profile_ids:
        profiles = list(
            (await db.execute(select(AccessProfile).where(AccessProfile.id.in_(profile_ids))))
            .scalars()
            .all()
        )
    elif role.access_profiles:
        profiles = list(role.access_profiles)
    holders: list[AccessHolder] = []
    if profiles:
        for profile in profiles:
            for identity, _membership in members:
                holders.append(
                    AccessHolder(
                        identity_id=identity.id,
                        username=identity.username,
                        display_name=identity.display_name,
                        email=identity.email,
                        lifecycle_state=identity.lifecycle_state,
                        via=VIA_PROFILE,
                        account_id=None,
                        account_name=None,
                        profile_id=profile.id,
                        profile_name=profile.name,
                        request_id=None,
                        granted_at=None,
                    )
                )
    else:
        for identity, _membership in members:
            holders.append(
                AccessHolder(
                    identity_id=identity.id,
                    username=identity.username,
                    display_name=identity.display_name,
                    email=identity.email,
                    lifecycle_state=identity.lifecycle_state,
                    via=VIA_PROFILE,
                    account_id=None,
                    account_name=None,
                    profile_id=None,
                    profile_name=None,
                    request_id=None,
                    granted_at=None,
                )
            )
    holders.sort(key=lambda row: (row.lifecycle_state == "active", row.username.lower()))
    return holders


__all__ = [
    "AccessHolder",
    "VIA_DIRECT",
    "VIA_PROFILE",
    "VIA_ROLE",
    "who_has_access_profile",
    "who_has_business_role",
    "who_has_entitlement",
]
