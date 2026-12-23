"""First-run setup endpoints."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.core.bootstrap import needs_setup
from app.core.security import hash_password
from app.db import get_db
from app.models.user import User
from app.schemas.auth import SetupRequest, SetupStatus, UserOut

router = APIRouter(prefix="/api/setup", tags=["setup"])


@router.get("/status", response_model=SetupStatus)
async def setup_status(db: Annotated[AsyncSession, Depends(get_db)]) -> SetupStatus:
    """Report whether the instance still needs its first admin user."""
    return SetupStatus(needs_setup=await needs_setup(db))


@router.post("", response_model=UserOut, status_code=201)
async def create_first_admin(
    payload: SetupRequest, db: Annotated[AsyncSession, Depends(get_db)]
) -> UserOut:
    """One-time admin creation; refused once any user exists."""
    if not await needs_setup(db):
        raise HTTPException(status_code=409, detail="Setup is already complete")
    user = User(
        username=payload.username,
        email=payload.email,
        password_hash=hash_password(payload.password),
        role="admin",
        is_active=True,
        must_change_password=False,
    )
    db.add(user)
    await db.flush()
    await append_audit(
        db,
        actor=payload.username,
        action="setup.admin_created",
        entity_type="user",
        entity_id=user.id,
        details={"username": user.username, "role": "admin"},
    )
    await db.commit()
    await db.refresh(user)
    return UserOut.model_validate(user)
