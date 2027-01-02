"""Auth dependencies: current user resolution and role-based access control.

Phase A roles:
- ``admin``: everything.
- ``auditor``: read-only access to all data + audit log.
- ``reviewer``: own profile only (campaigns arrive in a later phase).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import decode_session_token
from app.db import get_db
from app.models.user import User


async def _load_user(db: AsyncSession, token: str | None) -> User | None:
    if not token:
        return None
    claims = decode_session_token(token)
    if not claims:
        return None
    try:
        user = await db.get(User, int(claims["sub"]))
    except (KeyError, ValueError):
        return None
    if not user or not user.is_active:
        return None
    return user


async def get_current_user(request: Request, db: Annotated[AsyncSession, Depends(get_db)]) -> User:
    """Resolve the session cookie to an active user (Phase Q: API keys as a fallback principal)."""
    token = request.cookies.get("sia_session")
    user = await _load_user(db, token)
    if not user:
        # Phase Q (additive): ``Authorization: Bearer sia_…`` or ``X-API-Key`` resolves to the
        # key's machine user. Cookie sessions keep absolute priority; an invalid key still
        # answers 401 exactly like a missing cookie.
        secret = _api_key_secret(request)
        if secret:
            from app.services.api_keys import resolve_api_key

            key_user = await resolve_api_key(db, secret)
            if key_user is not None:
                request.state.user = key_user
                return key_user
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Cookie"},
        )
    request.state.user = user
    return user


def _api_key_secret(request: Request) -> str | None:
    """The presented API key secret, from ``Authorization: Bearer`` or ``X-API-Key``."""
    header = request.headers.get("authorization") or ""
    if header.lower().startswith("bearer "):
        candidate = header[7:].strip()
        if candidate.startswith("sia_"):
            return candidate
    candidate = (request.headers.get("x-api-key") or "").strip()
    return candidate or None


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_roles(*roles: str):
    """Dependency factory enforcing one of the given roles."""

    async def dependency(user: CurrentUser) -> User:
        if user.role not in roles:
            raise HTTPException(status_code=403, detail="Insufficient permissions")
        return user

    return dependency


require_admin = require_roles("admin")
require_auditor = require_roles("admin", "auditor")
require_writer = require_roles("admin", "reviewer")

AdminUser = Annotated[User, Depends(require_admin)]
ReadUser = Annotated[User, Depends(require_auditor)]
# Auditors are read-only (SPEC roles table): they may watch a request but never act on one.
WriteUser = Annotated[User, Depends(require_writer)]
