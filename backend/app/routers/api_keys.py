"""API keys (Phase Q): machine principals for programmatic access."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.core.auth import AdminUser
from app.db import get_db
from app.models.integrations import ApiKey
from app.models.user import ROLES, User
from app.schemas.integrations import ApiKeyCreate, ApiKeyCreated, ApiKeyList, ApiKeyOut
from app.services.api_keys import create_api_key, revoke_api_key

router = APIRouter(prefix="/api/auth/api-keys", tags=["api-keys"])


def _client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    return forwarded.split(",")[0].strip() if forwarded else None


async def _out(db: AsyncSession, row: ApiKey) -> ApiKeyOut:
    user = await db.get(User, row.user_id)
    return ApiKeyOut(
        id=row.id,
        name=row.name,
        prefix=row.prefix,
        role=user.role if user else "auditor",
        username=user.username if user else "",
        created_at=row.created_at,
        expires_at=row.expires_at,
        revoked_at=row.revoked_at,
        last_used_at=row.last_used_at,
    )


@router.get("", response_model=ApiKeyList)
async def list_keys(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: AdminUser,
) -> ApiKeyList:
    rows = (await db.execute(select(ApiKey).order_by(ApiKey.id))).scalars().all()
    items = [await _out(db, row) for row in rows]
    return ApiKeyList(items=items, total=len(items))


@router.post("", response_model=ApiKeyCreated, status_code=201)
async def create_key(
    payload: ApiKeyCreate,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> ApiKeyCreated:
    """Create a key; the plaintext secret is returned exactly once."""
    if payload.role not in ROLES:
        raise HTTPException(status_code=422, detail=f"role must be one of {', '.join(ROLES)}")
    row, secret = await create_api_key(
        db,
        name=payload.name,
        role=payload.role,
        created_by=admin.username,
        expires_at=payload.expires_at,
    )
    await append_audit(
        db,
        actor=admin.username,
        action="api_key.created",
        entity_type="api_key",
        entity_id=row.id,
        details={"name": row.name, "role": payload.role},
        ip_address=_client_ip(request),
    )
    await db.commit()
    out = await _out(db, row)
    return ApiKeyCreated(**out.model_dump(), secret=secret)


@router.delete("/{key_id}", status_code=204)
async def revoke_key(
    key_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> None:
    row = await db.get(ApiKey, key_id)
    if row is None:
        raise HTTPException(status_code=404, detail="API key not found")
    if row.revoked_at is not None:
        raise HTTPException(status_code=409, detail="API key is already revoked")
    await revoke_api_key(db, row, admin.username)
    await append_audit(
        db,
        actor=admin.username,
        action="api_key.revoked",
        entity_type="api_key",
        entity_id=row.id,
        details={"name": row.name, "prefix": row.prefix},
        ip_address=_client_ip(request),
    )
    await db.commit()
