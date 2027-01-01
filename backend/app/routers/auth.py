"""Authentication endpoints: login, logout, me, password change."""

from __future__ import annotations

from datetime import UTC, datetime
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
from app.schemas.auth import (
    ChangePasswordRequest,
    LoginRequest,
    MessageOut,
    UserOut,
    UserSelfUpdate,
)
from app.services.auth_service import (
    ResolvedAuth,
    authenticate_with_directory,
    directory_login_available,
    resolve_auth_mode,
)
from app.services.auth_settings import resolve_config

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
    """Authenticate with username + password; issues an httpOnly session cookie.

    When the username belongs to an identity whose profile uses directory sign-in, the
    password is verified by binding to the LDAP directory as that user (PTA) instead of
    against a local hash. The bootstrap admin always authenticates locally.
    """
    settings = get_settings()
    ip = _client_ip(request)
    username = payload.username.strip()
    if is_locked_out(username, ip):
        raise HTTPException(
            status_code=status.HTTP_423_LOCKED,
            detail=f"Account locked. Try again in {settings.lockout_duration_minutes} minutes.",
        )
    resolution = await resolve_auth_mode(db, username)
    if resolution.mode == "ldap":
        return await _login_with_directory(
            db, request, response, resolution, username, payload.password, ip
        )
    return await _login_local(db, request, response, username, payload.password, ip)


async def _login_local(
    db: AsyncSession,
    request: Request,
    response: Response,
    username: str,
    password: str,
    ip: str,
) -> UserOut:
    """Verify a local bcrypt password and issue a session."""
    user = await db.scalar(select(User).where(User.username == username))
    if user is None or not verify_password(password, user.password_hash):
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
    return await _finish_login(db, request, response, user, ip)


async def _login_with_directory(
    db: AsyncSession,
    request: Request,
    response: Response,
    resolution: ResolvedAuth,
    username: str,
    password: str,
    ip: str,
) -> UserOut:
    """Verify the password against the directory, then issue a normal session."""
    from app.services.pta import PTAError

    try:
        outcome = await authenticate_with_directory(db, resolution, username, password)
    except PTAError as exc:
        record_failed_login(username, ip)
        # Capture the id before rollback: rollback expires ORM instances, and touching
        # an expired relationship afterwards triggers a lazy load outside the greenlet.
        failed_identity_id = resolution.identity.id if resolution.identity else None
        await db.rollback()
        await append_audit(
            db,
            actor=username,
            action="pta_login_failed",
            entity_type="identity",
            entity_id=failed_identity_id,
            details={"username": username, "ip": ip, "reason": "directory_rejected"},
            ip_address=ip,
        )
        await db.commit()
        raise HTTPException(status_code=401, detail="Invalid username or password") from exc
    user: User = outcome["user"]
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account is disabled")
    clear_failed_logins(username, ip)
    token = create_session_token(user_id=user.id, username=user.username, role=user.role)
    _set_session_cookie(response, token)
    await append_audit(
        db,
        actor=user.username,
        action="pta_login_success",
        entity_type="user",
        entity_id=user.id,
        details={
            "username": user.username,
            "role": user.role,
            "identity_id": outcome["identity"].id if outcome["identity"] else None,
            "auth_source_id": resolution.auth_source.id if resolution.auth_source else None,
        },
        ip_address=ip,
    )
    await db.commit()
    await db.refresh(user)
    return UserOut.model_validate(user)


async def _finish_login(
    db: AsyncSession,
    request: Request,
    response: Response,
    user: User,
    ip: str,
) -> UserOut:
    """Issue a session for an authenticated local user."""
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account is disabled")
    clear_failed_logins(user.username, ip)
    user.last_login_at = datetime.now(UTC).replace(tzinfo=None)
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
    await db.refresh(user)
    return UserOut.model_validate(user)


@router.get("/options")
async def auth_options(db: Annotated[AsyncSession, Depends(get_db)]) -> dict[str, object]:
    """Public auth capabilities for the login screen (kept for older clients)."""
    directory = await directory_login_available(db)
    config = await resolve_config(db)
    return {
        "pta_enabled": directory,
        "pta_hint": directory,
        "entra_enabled": config.configured,
        "local_enabled": True,
        "auto_provision": get_settings().pta_auto_provision,
    }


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


@router.patch("/me", response_model=UserOut)
async def update_me(
    payload: UserSelfUpdate,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> UserOut:
    """Update the current user's UI preferences (language / time zone).

    Only the two preference fields are accepted; nothing else on the user record is mutable
    through this route.
    """
    data = payload.model_dump(exclude_unset=True)
    for field, value in data.items():
        # `timezone` / `language` are nullable and an explicit null clears them (falls back to
        # the instance default); every other field is read-only here and would already have been
        # rejected by the schema.
        if field in ("timezone", "language") or value is not None:
            setattr(user, field, value)
    await db.commit()
    await db.refresh(user)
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
