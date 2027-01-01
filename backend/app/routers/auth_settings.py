"""Authentication settings endpoints: Microsoft Entra SSO (DB-backed, env fallback).

Read access is granted to every authenticated role with read rights; every write is admin-only
and audited. The client secret is write-only: no endpoint returns it and no audit detail
carries it.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.core.auth import AdminUser, ReadUser
from app.db import get_db
from app.schemas.auth_settings import (
    AuthSettingsIn,
    AuthSettingsOut,
    AuthTestConnectionOut,
    AuthTestConnectionStep,
)
from app.services import entra_oidc
from app.services.auth_settings import (
    apply_settings,
    apply_to_config,
    apply_verification,
    resolve_config,
    settings_out,
    test_connection,
)

router = APIRouter(prefix="/api/settings/auth", tags=["auth-settings"])


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    return (
        forwarded.split(",")[0].strip()
        if forwarded
        else (request.client.host if request.client else "unknown")
    )


def _steps_payload(result) -> list[AuthTestConnectionStep]:
    return [
        AuthTestConnectionStep(step=item.step, ok=item.ok, detail=item.detail)
        for item in result.steps
    ]


@router.get("", response_model=AuthSettingsOut)
async def read_auth_settings(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> AuthSettingsOut:
    """Effective configuration (DB row, else environment). The secret is never returned."""
    return settings_out(await resolve_config(db))


@router.put("", response_model=AuthSettingsOut)
async def update_auth_settings(
    payload: AuthSettingsIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> AuthSettingsOut:
    """Persist the singleton. A save always creates the DB row (``source = db``)."""
    row, changes = await apply_settings(db, payload, actor=admin.username)
    # The effective OIDC config changed: drop single-use state and discovery/JWKS caches.
    entra_oidc.reset()
    await append_audit(
        db,
        actor=admin.username,
        action="auth.settings_update",
        entity_type="auth_settings",
        entity_id="app",
        details={"changes": changes, "enabled": bool(row.entra_enabled)},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return settings_out(await resolve_config(db))


@router.post("/test", response_model=AuthTestConnectionOut)
async def test_auth_connection(
    payload: AuthSettingsIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> AuthTestConnectionOut:
    """Run a real IdP round-trip against the typed configuration (nothing is persisted)."""
    config = await resolve_config(db)
    candidate = apply_to_config(config, payload)
    result = await test_connection(candidate)
    await append_audit(
        db,
        actor=admin.username,
        action="auth.test_connection",
        entity_type="auth_settings",
        entity_id="app",
        details={
            "ok": result.ok,
            "tenant_id": candidate.tenant_id,
            "client_id": candidate.client_id,
            "authority": candidate.authority,
            "error_code": result.error_code,
        },
        ip_address=_client_ip(request),
    )
    await db.commit()
    if result.ok:
        # A successful diagnostic marks the persisted configuration as verified.
        stored = await apply_verification(db, admin.username, candidate)
        if stored is not None:
            await db.commit()
    return AuthTestConnectionOut(
        ok=result.ok,
        steps=_steps_payload(result),
        error_code=result.error_code,
        message=result.message,
    )
