"""Identity profile endpoints (authoritative source + attribute mappings)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.core.auth import AdminUser, ReadUser
from app.db import get_db
from app.models.identity import Identity
from app.models.identity_profile import IdentityProfile
from app.schemas.domain import (
    IdentityProfileCreate,
    IdentityProfileOut,
    IdentityProfileUpdate,
)

router = APIRouter(prefix="/api/identity-profiles", tags=["identity-profiles"])


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    return (
        forwarded.split(",")[0].strip()
        if forwarded
        else (request.client.host if request.client else "unknown")
    )


def profile_out(profile: IdentityProfile, identity_count: int) -> IdentityProfileOut:
    """Serialize a profile with its identity count."""
    data = IdentityProfileOut.model_validate(profile).model_dump()
    data["identity_count"] = identity_count
    return IdentityProfileOut(**data)


async def count_identities(db: AsyncSession, profile_id: int) -> int:
    """Count identities owned by a profile."""
    value = await db.scalar(
        select(func.count())
        .select_from(Identity)
        .where(Identity.identity_profile_id == profile_id)
    )
    return int(value or 0)


@router.get("", response_model=list[IdentityProfileOut])
async def list_profiles(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> list[IdentityProfileOut]:
    """List identity profiles with identity counts."""
    rows = (
        (await db.execute(select(IdentityProfile).order_by(IdentityProfile.priority)))
        .scalars()
        .all()
    )
    out = []
    for profile in rows:
        count = await db.scalar(
            select(func.count())
            .select_from(Identity)
            .where(Identity.identity_profile_id == profile.id)
        )
        out.append(profile_out(profile, int(count or 0)))
    return out


@router.post("", response_model=IdentityProfileOut, status_code=201)
async def create_profile(
    payload: IdentityProfileCreate,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> IdentityProfileOut:
    """Create an identity profile for an authoritative source."""
    if await db.scalar(
        select(IdentityProfile.id).where(IdentityProfile.source_id == payload.source_id)
    ):
        raise HTTPException(status_code=409, detail="This source already has an identity profile")
    profile = IdentityProfile(
        name=payload.name,
        source_id=payload.source_id,
        priority=payload.priority,
        auth_mode=payload.normalized_auth_mode(),
        auth_source_id=payload.auth_source_id,
        attribute_mappings=payload.attribute_mappings,
        is_active=payload.is_active,
    )
    db.add(profile)
    await db.flush()
    await append_audit(
        db,
        actor=admin.username,
        action="identity_profile.create",
        entity_type="identity_profile",
        entity_id=profile.id,
        details={"name": profile.name, "source_id": profile.source_id},
        ip_address=_client_ip(request),
    )
    await db.commit()
    await db.refresh(profile)
    return profile_out(profile, 0)


@router.put("/{profile_id}", response_model=IdentityProfileOut)
async def update_profile(
    profile_id: int,
    payload: IdentityProfileUpdate,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> IdentityProfileOut:
    """Update an identity profile."""
    profile = await db.get(IdentityProfile, profile_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="Identity profile not found")
    data = payload.model_dump(exclude_unset=True)
    for field, value in data.items():
        if value is not None:
            setattr(profile, field, value)
    await append_audit(
        db,
        actor=admin.username,
        action="identity_profile.update",
        entity_type="identity_profile",
        entity_id=profile.id,
        details={"name": profile.name, "changes": sorted(data)},
        ip_address=_client_ip(request),
    )
    await db.commit()
    await db.refresh(profile)
    count = await db.scalar(
        select(func.count()).select_from(Identity).where(Identity.identity_profile_id == profile.id)
    )
    return profile_out(profile, int(count or 0))
