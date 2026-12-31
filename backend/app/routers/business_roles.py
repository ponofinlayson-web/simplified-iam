"""Business role endpoints: CRUD, members, birthright sweep and suggestions."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.core.auth import AdminUser, ReadUser
from app.db import get_db
from app.models.access_profile import AccessProfile
from app.models.business_role import BusinessRole
from app.models.identity import Identity
from app.schemas.business_role import (
    BirthrightResultOut,
    BusinessRoleCreate,
    BusinessRoleMemberIn,
    BusinessRoleMemberOut,
    BusinessRoleOut,
    BusinessRoleProfileOut,
    BusinessRoleUpdate,
    CooccurrenceSuggestionOut,
)
from app.services.birthright import generate_birthright
from app.services.business_roles import resolve_members
from app.services.cooccurrence import suggest_bundles

router = APIRouter(prefix="/api/business-roles", tags=["business-roles"])


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    return (
        forwarded.split(",")[0].strip()
        if forwarded
        else (request.client.host if request.client else "unknown")
    )


async def _out(db: AsyncSession, role: BusinessRole) -> BusinessRoleOut:
    members = await resolve_members(db, role)
    return BusinessRoleOut(
        id=role.id,
        name=role.name,
        description=role.description,
        owner_identity_id=role.owner_identity_id,
        is_active=role.is_active,
        birthright_enabled=role.birthright_enabled,
        membership_rule=role.membership_rule,
        access_profiles=[
            BusinessRoleProfileOut(id=profile.id, name=profile.name, source_id=profile.source_id)
            for profile in role.access_profiles
        ],
        members=[
            BusinessRoleMemberOut(
                id=identity.id,
                username=identity.username,
                display_name=identity.display_name,
                email=identity.email,
                lifecycle_state=identity.lifecycle_state,
                source=source,
            )
            for identity, source in members
        ],
        member_count=len(members),
    )


async def _load_access_profiles(
    db: AsyncSession, role: BusinessRole, profile_ids: list[int]
) -> None:
    if not profile_ids:
        role.access_profiles = []
        return
    rows = (
        (await db.execute(select(AccessProfile).where(AccessProfile.id.in_(profile_ids))))
        .scalars()
        .all()
    )
    if len(rows) != len(set(profile_ids)):
        raise HTTPException(status_code=422, detail="One or more access profiles do not exist")
    role.access_profiles = list(rows)


@router.get("", response_model=list[BusinessRoleOut])
async def list_business_roles(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> list[BusinessRoleOut]:
    """List business roles."""
    rows = (await db.execute(select(BusinessRole).order_by(BusinessRole.name))).scalars().all()
    return [await _out(db, role) for role in rows]


@router.get("/suggestions", response_model=list[CooccurrenceSuggestionOut])
async def cooccurrence_suggestions(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
    min_shared: int = 2,
    limit: int = 10,
) -> list[CooccurrenceSuggestionOut]:
    """Suggested bundles from access profiles that frequently co-occur (descriptive only)."""
    items = await suggest_bundles(db, min_shared=min_shared, limit=limit)
    return [CooccurrenceSuggestionOut(**item) for item in items]


@router.post("", response_model=BusinessRoleOut, status_code=201)
async def create_business_role(
    payload: BusinessRoleCreate,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> BusinessRoleOut:
    """Create a business role."""
    role = BusinessRole(
        name=payload.name,
        description=payload.description,
        owner_identity_id=payload.owner_identity_id,
        is_active=payload.is_active,
        birthright_enabled=payload.birthright_enabled,
        membership_rule=payload.membership_rule,
    )
    await _load_access_profiles(db, role, payload.access_profile_ids)
    db.add(role)
    await db.flush()
    await append_audit(
        db,
        actor=admin.username,
        action="business_role.create",
        entity_type="business_role",
        entity_id=role.id,
        details={
            "name": role.name,
            "access_profile_ids": payload.access_profile_ids,
            "birthright_enabled": role.birthright_enabled,
        },
        ip_address=_client_ip(request),
    )
    await db.commit()
    await db.refresh(role)
    return await _out(db, role)


@router.get("/{role_id}", response_model=BusinessRoleOut)
async def get_business_role(
    role_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> BusinessRoleOut:
    """Return one business role with its members."""
    role = await db.get(BusinessRole, role_id)
    if role is None:
        raise HTTPException(status_code=404, detail="Business role not found")
    return await _out(db, role)


@router.put("/{role_id}", response_model=BusinessRoleOut)
async def update_business_role(
    role_id: int,
    payload: BusinessRoleUpdate,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> BusinessRoleOut:
    """Update a business role."""
    role = await db.get(BusinessRole, role_id)
    if role is None:
        raise HTTPException(status_code=404, detail="Business role not found")
    if payload.name is not None:
        role.name = payload.name
    if payload.description is not None:
        role.description = payload.description
    if payload.owner_identity_id is not None:
        role.owner_identity_id = payload.owner_identity_id
    if payload.is_active is not None:
        role.is_active = payload.is_active
    if payload.birthright_enabled is not None:
        role.birthright_enabled = payload.birthright_enabled
    if payload.membership_rule is not None:
        role.membership_rule = payload.membership_rule
    if payload.access_profile_ids is not None:
        await _load_access_profiles(db, role, payload.access_profile_ids)
    await append_audit(
        db,
        actor=admin.username,
        action="business_role.update",
        entity_type="business_role",
        entity_id=role.id,
        details={"name": role.name},
        ip_address=_client_ip(request),
    )
    await db.commit()
    await db.refresh(role)
    return await _out(db, role)


@router.delete("/{role_id}", status_code=204)
async def delete_business_role(
    role_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> None:
    """Delete a business role."""
    role = await db.get(BusinessRole, role_id)
    if role is None:
        raise HTTPException(status_code=404, detail="Business role not found")
    await append_audit(
        db,
        actor=admin.username,
        action="business_role.delete",
        entity_type="business_role",
        entity_id=role.id,
        details={"name": role.name},
        ip_address=_client_ip(request),
    )
    await db.delete(role)
    await db.commit()


@router.post("/{role_id}/members", response_model=BusinessRoleOut)
async def add_member(
    role_id: int,
    payload: BusinessRoleMemberIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> BusinessRoleOut:
    """Add a manual member and (when birthright is on) generate their birthright requests."""
    role = await db.get(BusinessRole, role_id)
    if role is None:
        raise HTTPException(status_code=404, detail="Business role not found")
    identity = await db.get(Identity, payload.identity_id)
    if identity is None:
        raise HTTPException(status_code=404, detail="Identity not found")
    if identity not in role.members:
        role.members.append(identity)
    await append_audit(
        db,
        actor=admin.username,
        action="business_role.member_add",
        entity_type="business_role",
        entity_id=role.id,
        details={"name": role.name, "identity": identity.username},
        ip_address=_client_ip(request),
    )
    await db.commit()
    await db.refresh(role)
    if role.birthright_enabled:
        await generate_birthright(
            db, role, [identity.id], actor_user=admin, ip_address=_client_ip(request)
        )
        await db.commit()
    return await _out(db, role)


@router.delete("/{role_id}/members/{identity_id}", status_code=204)
async def remove_member(
    role_id: int,
    identity_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> None:
    """Remove a manual member."""
    role = await db.get(BusinessRole, role_id)
    if role is None:
        raise HTTPException(status_code=404, detail="Business role not found")
    identity = await db.get(Identity, identity_id)
    if identity is not None and identity in role.members:
        role.members.remove(identity)
    await append_audit(
        db,
        actor=admin.username,
        action="business_role.member_remove",
        entity_type="business_role",
        entity_id=role.id,
        details={"name": role.name, "identity_id": identity_id},
        ip_address=_client_ip(request),
    )
    await db.commit()


@router.post("/{role_id}/birthright/generate", response_model=BirthrightResultOut)
async def generate_birthright_requests(
    role_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
    identity_ids: list[int] | None = None,
) -> BirthrightResultOut:
    """Generate birthright requests for the role's members (default: all current members)."""
    role = await db.get(BusinessRole, role_id)
    if role is None:
        raise HTTPException(status_code=404, detail="Business role not found")
    if identity_ids is None:
        identity_ids = [identity.id for identity, _ in await resolve_members(db, role)]
    result = await generate_birthright(
        db, role, identity_ids, actor_user=admin, ip_address=_client_ip(request)
    )
    await db.commit()
    return BirthrightResultOut(**result)
