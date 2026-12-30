"""User administration endpoints (admin only)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.core.auth import AdminUser, require_admin
from app.core.security import hash_password
from app.db import get_db
from app.models.user import ROLES, User
from app.schemas.auth import UserCreate, UserOut, UserUpdate

router = APIRouter(prefix="/api/users", tags=["users"], dependencies=[Depends(require_admin)])


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    return (
        forwarded.split(",")[0].strip()
        if forwarded
        else (request.client.host if request.client else "unknown")
    )


def _validate_role(role: str | None) -> str | None:
    if role is None:
        return None
    if role not in ROLES:
        raise HTTPException(status_code=422, detail=f"Role must be one of {ROLES}")
    return role


@router.get("", response_model=list[UserOut])
async def list_users(
    db: Annotated[AsyncSession, Depends(get_db)],
    role: str | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[UserOut]:
    """List application users."""
    query = select(User)
    if role:
        query = query.where(User.role == role)
    if q:
        query = query.where(User.username.ilike(f"%{q}%"))
    rows = (await db.execute(query.order_by(User.id).limit(limit).offset(offset))).scalars().all()
    return [UserOut.model_validate(row) for row in rows]


@router.get("/count")
async def count_users(db: Annotated[AsyncSession, Depends(get_db)]) -> dict[str, int]:
    """Return the total user count."""
    return {"total": int(await db.scalar(select(func.count()).select_from(User)) or 0)}


@router.post("", response_model=UserOut, status_code=201)
async def create_user(
    payload: UserCreate,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> UserOut:
    """Create a user (admin only)."""
    role = _validate_role(payload.role)
    exists = await db.scalar(select(User.id).where(User.username == payload.username))
    if exists:
        raise HTTPException(status_code=409, detail="Username already exists")
    user = User(
        username=payload.username,
        email=payload.email,
        password_hash=hash_password(payload.password),
        role=role or "auditor",
        is_active=True,
        must_change_password=payload.must_change_password,
        identity_id=payload.identity_id,
    )
    db.add(user)
    await db.flush()
    await append_audit(
        db,
        actor=admin.username,
        action="user.create",
        entity_type="user",
        entity_id=user.id,
        details={"username": user.username, "role": user.role},
        ip_address=_client_ip(request),
    )
    await db.commit()
    await db.refresh(user)
    return UserOut.model_validate(user)


@router.put("/{user_id}", response_model=UserOut)
async def update_user(
    user_id: int,
    payload: UserUpdate,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> UserOut:
    """Update a user (admin only)."""
    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    changes: dict[str, object] = {}
    for field in ("email", "is_active", "must_change_password"):
        value = getattr(payload, field)
        if value is not None:
            setattr(user, field, value)
            changes[field] = value
    if payload.role is not None:
        user.role = _validate_role(payload.role)
        changes["role"] = user.role
    if payload.identity_id is not None:
        user.identity_id = payload.identity_id
        changes["identity_id"] = payload.identity_id
    for field in ("timezone", "language"):
        value = getattr(payload, field)
        if value is not None:
            setattr(user, field, value)
            changes[field] = value
    if payload.password:
        user.password_hash = hash_password(payload.password)
        changes["password"] = "***"
    await append_audit(
        db,
        actor=admin.username,
        action="user.update",
        entity_type="user",
        entity_id=user.id,
        details={"username": user.username, "changes": changes},
        ip_address=_client_ip(request),
    )
    await db.commit()
    await db.refresh(user)
    return UserOut.model_validate(user)


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user(
    user_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> None:
    """Delete a user (admin only); the last admin cannot be removed."""
    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    admins = int(
        await db.scalar(select(func.count()).select_from(User).where(User.role == "admin")) or 0
    )
    if user.role == "admin" and admins <= 1:
        raise HTTPException(status_code=409, detail="Cannot delete the last admin user")
    await append_audit(
        db,
        actor=admin.username,
        action="user.delete",
        entity_type="user",
        entity_id=user.id,
        details={"username": user.username},
        ip_address=_client_ip(request),
    )
    await db.delete(user)
    await db.commit()
