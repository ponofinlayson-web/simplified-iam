"""Identity precedence endpoints: ordered authoritative sources, live impact preview, recompute."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.core.auth import AdminUser, CurrentUser
from app.db import get_db
from app.models.account import Account
from app.models.identity import Identity
from app.models.identity_profile import IdentityProfile
from app.models.source import DataSource
from app.schemas.governance import (
    PrecedenceApplied,
    PrecedenceImpact,
    PrecedenceOut,
    PrecedenceRecomputeOut,
    PrecedenceUpdate,
)
from app.services import precedence

router = APIRouter(prefix="/api/identities/precedence", tags=["identity-precedence"])

NON_AUTHORITATIVE_WARNING = (
    "Only sources marked authoritative take part in identity precedence. Mark a source "
    "authoritative on the Sources page to include it here."
)


def _client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else None


async def _counts(db: AsyncSession, source_ids: list[int]) -> dict[int, dict[str, int]]:
    accounts = (
        await db.execute(
            select(Account.source_id, func.count())
            .where(Account.source_id.in_(source_ids))
            .group_by(Account.source_id)
        )
    ).all()
    identities = (
        await db.execute(
            select(Identity.attribute_source_id, func.count())
            .where(Identity.attribute_source_id.in_(source_ids))
            .group_by(Identity.attribute_source_id)
        )
    ).all()
    account_map = {int(source_id): int(count) for source_id, count in accounts}
    identity_map = {int(source_id): int(count) for source_id, count in identities}
    return {
        source_id: {
            "account_count": account_map.get(source_id, 0),
            "identity_count": identity_map.get(source_id, 0),
        }
        for source_id in source_ids
    }


async def precedence_out(db: AsyncSession) -> PrecedenceOut:
    sources = await precedence.authoritative_sources(db)
    order = await precedence.current_order(db)
    settings = await precedence.load_settings(db)
    profiles = {
        profile.source_id: profile
        for profile in (await db.execute(select(IdentityProfile))).scalars().all()
    }
    ids = [source.id for source in sources] or [0]
    counts = await _counts(db, ids)
    non_auth = list(
        (
            await db.execute(
                select(DataSource)
                .where(DataSource.is_authoritative.is_(False))
                .order_by(DataSource.id)
            )
        )
        .scalars()
        .all()
    )
    non_auth_counts = await _counts(db, [source.id for source in non_auth] or [0])
    non_authoritative = []
    for source in non_auth:
        row = non_auth_counts.get(source.id, {})
        non_authoritative.append(
            {
                "id": source.id,
                "name": source.name,
                "source_type": source.source_type,
                "rank": 0,
                "account_count": row.get("account_count", 0),
                "identities": row.get("identity_count", 0),
                "has_profile": source.id in profiles,
                "profile_name": profiles[source.id].name if source.id in profiles else None,
            }
        )
    ordered = {source.id: source for source in sources}
    rows = []
    for rank, source_id in enumerate(order, start=1):
        source = ordered.get(source_id)
        if source is None:
            continue
        row = counts.get(source_id, {})
        profile = profiles.get(source_id)
        rows.append(
            {
                "id": source_id,
                "name": source.name,
                "source_type": source.source_type,
                "rank": rank,
                "account_count": row.get("account_count", 0),
                "identities": row.get("identity_count", 0),
                "has_profile": profile is not None,
                "profile_name": profile.name if profile else None,
            }
        )
    total = await precedence.identity_count(db)
    unclaimed = len(await precedence.identities_without_source(db))
    missing = [row for row in rows if not row["has_profile"]]
    return PrecedenceOut(
        order=rows,
        source_ids=order,
        authoritative_missing_profile=missing,
        non_authoritative=non_authoritative,
        updated_by=settings.updated_by,
        updated_at=settings.updated_at,
        total_identities=total,
        unclaimed_identities=unclaimed,
    )


@router.get("", response_model=PrecedenceOut)
async def get_precedence(
    db: Annotated[AsyncSession, Depends(get_db)], _user: CurrentUser
) -> PrecedenceOut:
    return await precedence_out(db)


@router.post("/preview", response_model=PrecedenceImpact)
async def preview_order(
    payload: PrecedenceUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    _user: CurrentUser,
) -> Any:
    sources = await precedence.authoritative_sources(db)
    order = precedence.normalize_order(payload.source_ids, [source.id for source in sources])
    impact = await precedence.affected_by_new_order(db, order)
    return PrecedenceImpact(**impact, source_ids=order)


@router.put("", response_model=PrecedenceApplied)
async def update_order(
    payload: PrecedenceUpdate,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> PrecedenceApplied:
    if not payload.confirm:
        raise HTTPException(428, "Confirm the precedence change (confirm=true)")
    if await precedence.identity_count(db) > precedence.MAX_IDENTITIES:
        raise HTTPException(
            400,
            "More than 100 000 identities: run the recompute from a maintenance window",
        )
    before = await precedence.current_order(db)
    _row, order = await precedence.save_order(db, payload.source_ids, actor=admin.username)
    result = await precedence.recompute_identities(db)
    await append_audit(
        db,
        actor=admin.username,
        action="identity.precedence_update",
        entity_type="identity_settings",
        entity_id=1,
        details={
            "before": before,
            "after": order,
            "attribute_source_changed": result.attribute_source_changed,
            "manager_changed": result.manager_changed,
            "value_changes": result.value_changes,
        },
        ip_address=_client_ip(request),
    )
    await db.commit()
    out = await precedence_out(db)
    return PrecedenceApplied(**out.model_dump(), recompute=result.as_dict())


recompute_router = APIRouter(prefix="/api/identities", tags=["identity-precedence"])


@recompute_router.post("/recompute", response_model=PrecedenceRecomputeOut)
async def recompute(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> Any:
    result = await precedence.recompute_identities(db)
    await append_audit(
        db,
        actor=admin.username,
        action="settings.identity_precedence.recompute",
        entity_type="identity_settings",
        entity_id=1,
        details=result.as_dict(),
        ip_address=_client_ip(request),
    )
    await db.commit()
    return result.as_dict()


@router.get("/source/{identity_id}", response_model=dict)
async def identity_attribute_source(
    identity_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _user: CurrentUser,
) -> dict[str, Any]:
    """Which source currently supplies an identity's attributes (the identities page badge)."""
    identity = await db.get(Identity, identity_id)
    if identity is None:
        raise HTTPException(404, "Identity not found")
    source = (
        await db.get(DataSource, identity.attribute_source_id)
        if identity.attribute_source_id
        else None
    )
    rank: int | None = None
    fields: list[str] = []
    if source is not None:
        rank_map = await precedence.precedence_rank(db)
        rank = rank_map.get(source.id)
        profile = (
            await db.scalar(select(IdentityProfile).where(IdentityProfile.source_id == source.id))
            if source is not None
            else None
        )
        if profile is not None:
            fields = [
                str(mapping.get("identity_attr"))
                for mapping in profile.attribute_mappings or []
                if mapping.get("identity_attr")
                and mapping.get("identity_attr") != "username"
                and mapping.get("identity_attr") in precedence.MAPPED_IDENTITY_FIELDS
            ]
    return {
        "identity_id": identity.id,
        "attribute_source_id": identity.attribute_source_id,
        "attribute_source_name": source.name if source else None,
        "manager_locked": identity.manager_locked,
        "source_id": source.id if source else None,
        "source_name": source.name if source else None,
        "rank": rank,
        "authoritative": bool(source and source.is_authoritative),
        "fields": fields,
        # Only the manager can be locked by hand; everything else follows the winning source.
        "manual_fields": ["manager"] if identity.manager_locked else [],
    }
