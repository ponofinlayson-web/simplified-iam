"""Authentication endpoints: login, logout, me, password change."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.core.auth import get_current_user
from app.core.security import (
    clear_failed_logins,
    create_session_token,
    hash_password,
    is_locked_out,
    record_failed_login,
    verify_password,
)
from app.core.settings import get_settings
from app.db import get_db
from app.models.user import User
from app.schemas.auth import ChangePasswordRequest, LoginRequest, MessageOut, UserOut

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _set_session_cookie(response: Response, token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        key=settings.session_cookie,
        value=token,
        max_age=settings.session_lifetime_minutes * 60,
        httponly=True,
        samesite="lax",
        secure=settings.is_production,
        path="/",
    )


@router.post("/login", response_model=UserOut)
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> UserOut:
    """Authenticate with username + password; issues an httpOnly session cookie."""
    settings = get_settings()
    ip = _client_ip(request)
    username = payload.username.strip()
    if is_locked_out(username, ip):
        raise HTTPException(
            status_code=status.HTTP_423_LOCKED,
            detail=f"Account locked. Try again in {settings.lockout_duration_minutes} minutes.",
        )
    user = await db.scalar(select(User).where(User.username == username))
    if user is None or not verify_password(payload.password, user.password_hash):
        record_failed_login(username, ip)
        await append_audit(
            db,
            actor=username,
            action="auth.login_failed",
            entity_type="user",
            entity_id=user.id if user else None,
            details={"username": username, "ip": ip},
            ip_address=ip,
        )
        await db.commit()
        raise HTTPException(status_code=401, detail="Invalid username or password")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account is disabled")
    clear_failed_logins(username, ip)
    token = create_session_token(user_id=user.id, username=user.username, role=user.role)
    _set_session_cookie(response, token)
    await append_audit(
        db,
        actor=user.username,
        action="auth.login",
        entity_type="user",
        entity_id=user.id,
        details={"username": user.username, "role": user.role},
        ip_address=ip,
    )
    await db.commit()
    return UserOut.model_validate(user)


@router.post("/logout", response_model=MessageOut)
async def logout(
    request: Request,
    response: Response,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> MessageOut:
    """Clear the session cookie and record the logout."""
    settings = get_settings()
    response.delete_cookie(key=settings.session_cookie, path="/")
    await append_audit(
        db,
        actor=user.username,
        action="auth.logout",
        entity_type="user",
        entity_id=user.id,
        details={"username": user.username},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return MessageOut(message="Signed out")


@router.get("/me", response_model=UserOut)
async def me(user: Annotated[User, Depends(get_current_user)]) -> UserOut:
    """Return the current authenticated user."""
    return UserOut.model_validate(user)


@router.post("/change-password", response_model=MessageOut)
async def change_password(
    payload: ChangePasswordRequest,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> MessageOut:
    """Change the current user's password (verifies the current one)."""
    if not verify_password(payload.current_password, user.password_hash):
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    if payload.current_password == payload.new_password:
        raise HTTPException(status_code=400, detail="New password must differ from the current one")
    user.password_hash = hash_password(payload.new_password)
    user.must_change_password = False
    await append_audit(
        db,
        actor=user.username,
        action="auth.change_password",
        entity_type="user",
        entity_id=user.id,
        details={"username": user.username},
    )
    await db.commit()
    return MessageOut(message="Password updated")
