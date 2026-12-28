"""Access profile endpoints: CRUD plus assignment."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.audit import append_audit
from app.core.auth import AdminUser, CurrentUser, ReadUser
from app.db import get_db
from app.models.access_profile import AccessProfile
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.models.source import DataSource
from app.schemas.domain import (
    AccessProfileCreate,
    AccessProfileOut,
    AccessProfileUpdate,
    AssignIn,
    ProfileHolder,
)
from app.services.catalog.queries import link_summaries

router = APIRouter(prefix="/api/access-profiles", tags=["access-profiles"])


async def _sod_block_names(
    db: AsyncSession, profile: AccessProfile, identity_ids: list[int]
) -> list[str]:
    """Names of ``block`` policies any of these identities would trip by gaining the profile."""
    from app.services.sod.preventive import check_additions

    names: list[str] = []
    entitlement_ids = {item.id for item in profile.entitlements}
    for identity_id in identity_ids:
        check = await check_additions(
            db, identity_id=identity_id, added_entitlement_ids=entitlement_ids
        )
        names.extend(item["policy_name"] for item in check.blocking)
    return sorted(set(names))


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    return (
        forwarded.split(",")[0].strip()
        if forwarded
        else (request.client.host if request.client else "unknown")
    )


async def _out(
    db: AsyncSession,
    profile: AccessProfile,
    source_names: dict[int, str] | None = None,
) -> AccessProfileOut:
    summaries = await link_summaries(db, [item.id for item in profile.entitlements])
    return AccessProfileOut(
        id=profile.id,
        name=profile.name,
        description=profile.description,
        source_id=profile.source_id,
        owner_identity_id=profile.owner_identity_id,
        is_active=profile.is_active,
        entitlements=[
            {
                "id": entitlement.id,
                "name": entitlement.name,
                "is_privileged": entitlement.is_privileged,
                "entitlement_type": entitlement.entitlement_type,
            }
            for entitlement in profile.entitlements
        ],
        holder_count=len(profile.identities),
        source_name=source_names.get(profile.source_id) if source_names else None,
        privileged_via_catalog=[summary for summary in summaries.values() if summary.privileged],
        requestable=profile.requestable,
        approval_route=profile.approval_route,
        route_other_identity_id=profile.route_other_identity_id,
        reminder_policy=profile.reminder_policy,
    )


async def _source_names(db: AsyncSession) -> dict[int, str]:
    rows = await db.execute(select(DataSource.id, DataSource.name))
    return {row.id: row.name for row in rows}


REQUEST_ROUTE_ROLES = ("manager", "source_owner", "technician", "administrator", "other")


def _validate_route(payload: AccessProfileCreate | AccessProfileUpdate) -> list[str] | None:
    """Validate the request settings: vocabulary, ``other`` needs an identity, no duplicates."""
    route = payload.approval_route
    if route is None:
        return None
    for role in route:
        if role not in REQUEST_ROUTE_ROLES:
            raise HTTPException(
                status_code=422,
                detail=f"Unknown approval route role '{role}'; use manager, source owner, "
                "technician, administrator or other",
            )
    if "other" in route and payload.route_other_identity_id is None:
        raise HTTPException(
            status_code=400,
            detail="Pick an identity for the 'other' role of the approval route",
        )
    if len(set(route)) != len(route):
        raise HTTPException(status_code=422, detail="Approval route roles must be unique")
    return route


async def _ensure_not_privileged_with_empty_route(db: AsyncSession, profile: AccessProfile) -> None:
    """``[]`` is an explicit empty route: a privileged profile may not use it (400)."""
    if profile.approval_route != [] or not profile.entitlements:
        return
    from app.services.requests.common import profile_privileged

    if await profile_privileged(db, profile):
        raise HTTPException(
            status_code=400,
            detail="A profile with a privileged entitlement needs an approver: the approval "
            "route cannot be empty",
        )


async def _load(profile: AccessProfile, db: AsyncSession, entitlement_ids: list[int]) -> None:
    """Validate and attach entitlements (all from the profile's source)."""
    if not entitlement_ids:
        return
    rows = (
        (await db.execute(select(Entitlement).where(Entitlement.id.in_(entitlement_ids))))
        .scalars()
        .all()
    )
    if len(rows) != len(set(entitlement_ids)):
        raise HTTPException(status_code=422, detail="One or more entitlements do not exist")
    if any(row.source_id != profile.source_id for row in rows):
        raise HTTPException(
            status_code=422, detail="Access profile entitlements must belong to its source"
        )
    profile.entitlements = list(rows)


@router.get("", response_model=list[AccessProfileOut])
async def list_access_profiles(
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
    source_id: int | None = None,
    limit: int = 100,
) -> list[AccessProfileOut]:
    """List access profiles.

    Reviewers (the requesters) see only active, requestable profiles — the picker's scope;
    admins and auditors see every profile.
    """
    query = select(AccessProfile).options(selectinload(AccessProfile.identities))
    if source_id is not None:
        query = query.where(AccessProfile.source_id == source_id)
    if user.role == "reviewer":
        query = query.where(AccessProfile.is_active.is_(True), AccessProfile.requestable.is_(True))
    rows = (await db.execute(query.order_by(AccessProfile.name).limit(limit))).scalars().all()
    names = await _source_names(db)
    return [await _out(db, row, names) for row in rows]


@router.post("", response_model=AccessProfileOut, status_code=201)
async def create_access_profile(
    payload: AccessProfileCreate,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> AccessProfileOut:
    """Create an access profile bundling entitlements from one source."""
    profile = AccessProfile(
        name=payload.name,
        description=payload.description,
        source_id=payload.source_id,
        owner_identity_id=payload.owner_identity_id,
        is_active=payload.is_active,
        requestable=payload.requestable,
        approval_route=_validate_route(payload),
        route_other_identity_id=payload.route_other_identity_id,
        reminder_policy=payload.reminder_policy,
    )
    await _load(profile, db, payload.entitlement_ids)
    await _ensure_not_privileged_with_empty_route(db, profile)
    # flush() expires attributes; keep the names for the audit entry before it.
    entitlement_names = [entitlement.name for entitlement in profile.entitlements]
    if payload.identity_ids:
        identities = (
            (await db.execute(select(Identity).where(Identity.id.in_(payload.identity_ids))))
            .scalars()
            .all()
        )
        profile.identities = list(identities)
        blocked = await _sod_block_names(db, profile, payload.identity_ids)
        if blocked:
            raise HTTPException(
                status_code=409,
                detail=f"{profile.name} cannot be assigned: it conflicts with {', '.join(blocked)}",
            )
    db.add(profile)
    await db.flush()
    await append_audit(
        db,
        actor=admin.username,
        action="access_profile.create",
        entity_type="access_profile",
        entity_id=profile.id,
        details={
            "name": profile.name,
            "source_id": profile.source_id,
            "entitlements": entitlement_names,
        },
        ip_address=_client_ip(request),
    )
    await db.commit()
    await db.refresh(profile)
    if payload.identity_ids:
        from app.services.policy_hooks import after_access_change

        await after_access_change(db, identity_ids=set(payload.identity_ids))
        await db.commit()
    return await _out(db, profile)


@router.get("/{profile_id}", response_model=AccessProfileOut)
async def get_access_profile(
    profile_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
) -> AccessProfileOut:
    """Return one access profile (reviewers: active and requestable ones only)."""
    profile = await db.get(AccessProfile, profile_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="Access profile not found")
    if user.role == "reviewer" and not (profile.is_active and profile.requestable):
        raise HTTPException(status_code=403, detail="Insufficient permissions")
    return await _out(db, profile)


@router.put("/{profile_id}", response_model=AccessProfileOut)
async def update_access_profile(
    profile_id: int,
    payload: AccessProfileUpdate,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> AccessProfileOut:
    """Update an access profile."""
    profile = await db.get(AccessProfile, profile_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="Access profile not found")
    if payload.name is not None:
        profile.name = payload.name
    if payload.description is not None:
        profile.description = payload.description
    if payload.owner_identity_id is not None:
        profile.owner_identity_id = payload.owner_identity_id
    if payload.is_active is not None:
        profile.is_active = payload.is_active
    if payload.requestable is not None:
        profile.requestable = payload.requestable
    if payload.approval_route is not None:
        profile.approval_route = _validate_route(payload)
    if payload.route_other_identity_id is not None:
        profile.route_other_identity_id = payload.route_other_identity_id
    if payload.reminder_policy is not None:
        profile.reminder_policy = payload.reminder_policy
    if payload.entitlement_ids is not None:
        await _load(profile, db, payload.entitlement_ids)
    await _ensure_not_privileged_with_empty_route(db, profile)
    if payload.identity_ids is not None:
        identities = (
            (await db.execute(select(Identity).where(Identity.id.in_(payload.identity_ids))))
            .scalars()
            .all()
        )
        profile.identities = list(identities)
        blocked = await _sod_block_names(db, profile, payload.identity_ids)
        if blocked:
            raise HTTPException(
                status_code=409,
                detail=f"{profile.name} cannot be assigned: it conflicts with {', '.join(blocked)}",
            )
    await append_audit(
        db,
        actor=admin.username,
        action="access_profile.update",
        entity_type="access_profile",
        entity_id=profile.id,
        details={"name": profile.name},
        ip_address=_client_ip(request),
    )
    await db.commit()
    await db.refresh(profile)
    if payload.identity_ids is not None:
        from app.services.policy_hooks import after_access_change

        await after_access_change(db, identity_ids=set(payload.identity_ids))
        await db.commit()
    return await _out(db, profile)


@router.delete("/{profile_id}", status_code=204)
async def delete_access_profile(
    profile_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> None:
    """Delete an access profile."""
    profile = await db.get(AccessProfile, profile_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="Access profile not found")
    await append_audit(
        db,
        actor=admin.username,
        action="access_profile.delete",
        entity_type="access_profile",
        entity_id=profile.id,
        details={"name": profile.name},
        ip_address=_client_ip(request),
    )
    await db.delete(profile)
    await db.commit()


@router.post("/{profile_id}/assign", response_model=AccessProfileOut)
async def assign_access_profile(
    profile_id: int,
    payload: AssignIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> AccessProfileOut:
    """Assign an access profile to an identity (manual in v1; no provisioning)."""
    from app.services.sod.preventive import check_additions

    profile = await db.get(AccessProfile, profile_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="Access profile not found")
    identity = await db.get(Identity, payload.identity_id)
    if identity is None:
        raise HTTPException(status_code=404, detail="Identity not found")
    if not profile.is_active:
        raise HTTPException(status_code=409, detail="Inactive access profiles cannot be assigned")
    # Phase I: a ``block`` policy refuses the assignment; a ``warn`` one is returned.
    sod = await check_additions(
        db,
        identity_id=identity.id,
        added_entitlement_ids={item.id for item in profile.entitlements},
    )
    if sod.blocked:
        names = ", ".join(sorted({item["policy_name"] for item in sod.blocking}))
        raise HTTPException(
            status_code=409,
            detail=f"{identity.display_name or identity.username} cannot hold {profile.name}: "
            f"it conflicts with {names}",
        )
    if identity not in profile.identities:
        profile.identities.append(identity)
    await append_audit(
        db,
        actor=admin.username,
        action="access_profile.assign",
        entity_type="access_profile",
        entity_id=profile.id,
        details={"name": profile.name, "identity": identity.username},
        ip_address=_client_ip(request),
    )
    await db.commit()
    await db.refresh(profile)
    # Phase I: re-evaluate the affected identity's violations and risk signals.
    from app.services.policy_hooks import after_access_change

    await after_access_change(db, identity_ids={identity.id})
    await db.commit()
    out = await _out(db, profile)
    out.warnings = [{"policy_name": item["policy_name"]} for item in sod.warning]
    return out


@router.post("/{profile_id}/unassign", response_model=AccessProfileOut)
async def unassign_access_profile(
    profile_id: int,
    payload: AssignIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> AccessProfileOut:
    """Remove an access profile assignment from an identity."""
    profile = await db.get(AccessProfile, profile_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="Access profile not found")
    identity = await db.get(Identity, payload.identity_id)
    if identity is not None and identity in profile.identities:
        profile.identities.remove(identity)
    await append_audit(
        db,
        actor=admin.username,
        action="access_profile.unassign",
        entity_type="access_profile",
        entity_id=profile.id,
        details={"name": profile.name, "identity_id": payload.identity_id},
        ip_address=_client_ip(request),
    )
    await db.commit()
    await db.refresh(profile)
    return await _out(db, profile)


@router.get("/{profile_id}/holders", response_model=list[ProfileHolder])
async def list_access_profile_holders(
    profile_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> list[ProfileHolder]:
    """Identities currently holding the profile."""
    profile = await db.get(AccessProfile, profile_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="Access profile not found")
    return [
        ProfileHolder(
            id=identity.id,
            username=identity.username,
            display_name=identity.display_name,
            email=identity.email,
            lifecycle_state=identity.lifecycle_state,
        )
        for identity in profile.identities
    ]
