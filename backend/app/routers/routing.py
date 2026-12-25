"""Routing settings endpoints: default routes, independence switches, technician, live preview."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.core.auth import AdminUser, CurrentUser
from app.db import get_db
from app.models.identity import Identity
from app.models.source import DataSource
from app.schemas.governance import (
    RoutePreviewIn,
    RoutePreviewOut,
    RoutingSettingsIn,
    RoutingSettingsOut,
)
from app.services import routing

router = APIRouter(prefix="/api/settings/routing", tags=["routing"])


def _client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else None


async def _out(db: AsyncSession) -> RoutingSettingsOut:
    row = await routing.load_routing_settings(db)
    data = routing.routing_out(row)
    technician_name = await routing.identity_label(db, row.default_technician_identity_id)
    return RoutingSettingsOut(**data, default_technician_name=technician_name)


@router.get("", response_model=RoutingSettingsOut)
async def get_routing(
    db: Annotated[AsyncSession, Depends(get_db)], _user: CurrentUser
) -> RoutingSettingsOut:
    return await _out(db)


@router.put("", response_model=RoutingSettingsOut)
async def update_routing(
    payload: RoutingSettingsIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> RoutingSettingsOut:
    if payload.default_technician_identity_id is not None:
        identity = await db.get(Identity, payload.default_technician_identity_id)
        if identity is None:
            raise HTTPException(422, "That technician identity does not exist")
    before = routing.routing_out(await routing.load_routing_settings(db))
    row = await routing.apply_routing_settings(db, payload, actor=admin.username)
    after = routing.routing_out(row)
    await append_audit(
        db,
        actor=admin.username,
        action="settings.routing.update",
        entity_type="routing_settings",
        entity_id=1,
        details={"before": before, "after": after},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return await _out(db)


@router.post("/preview", response_model=RoutePreviewOut)
async def preview_route(
    payload: RoutePreviewIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    _user: CurrentUser,
) -> Any:
    identity = await db.get(Identity, payload.identity_id)
    if identity is None:
        raise HTTPException(404, "Identity not found")
    source = await db.get(DataSource, payload.source_id) if payload.source_id else None
    settings = await routing.load_routing_settings(db)
    resolution = await routing.resolve_route(
        db,
        payload.route,
        identity=identity,
        source=source,
        exclude_identity_id=payload.exclude_identity_id,
        other_identity_id=payload.other_identity_id,
        fallback_to_admins=(
            payload.fallback_to_admins
            if payload.fallback_to_admins is not None
            else settings.fallback_to_admins
        ),
        default_technician_identity_id=(
            payload.default_technician_identity_id
            if payload.default_technician_identity_id is not None
            else settings.default_technician_identity_id
        ),
    )
    return RoutePreviewOut(
        role=resolution.role,
        identity_id=resolution.identity_id,
        identity_name=await routing.identity_label(db, resolution.identity_id),
        is_admin_fallback=resolution.is_admin_fallback,
        roles_tried=resolution.roles_tried,
        skipped=resolution.skipped,
    )


@router.get("/identities", response_model=list[dict[str, Any]])
async def list_identities_for_routing(
    db: Annotated[AsyncSession, Depends(get_db)],
    _user: CurrentUser,
    q: str | None = None,
) -> list[dict[str, Any]]:
    """Search identities for the technician / 'other' pickers."""
    query = select(Identity).order_by(Identity.username).limit(50)
    if q:
        query = query.where(
            Identity.username.ilike(f"%{q}%")
            | Identity.display_name.ilike(f"%{q}%")
            | Identity.email.ilike(f"%{q}%")
        )
    return [
        {
            "id": row.id,
            "username": row.username,
            "display_name": row.display_name,
            "email": row.email,
        }
        for row in (await db.execute(query)).scalars().all()
    ]
