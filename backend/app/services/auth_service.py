"""Authentication orchestration shared by the login endpoint and PTA.

Keeps the HTTP layer thin: this module resolves *how* a username should authenticate
(local password vs directory pass-through), applies the admin escape hatch, and
auto-provisions application users for directory users on first successful sign-in.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.settings import get_settings
from app.models.identity import Identity
from app.models.identity_profile import IdentityProfile
from app.models.source import DataSource
from app.models.user import ROLES, User
from app.services import pta

logger = logging.getLogger("simplified-iam.auth")

ADMIN_USERNAME = "admin"


@dataclass
class ResolvedAuth:
    """How a login attempt should be authenticated."""

    mode: str  # "local" | "ldap"
    profile: IdentityProfile | None = None
    auth_source: DataSource | None = None
    identity: Identity | None = None


def _normalize_role(role: str | None) -> str:
    value = (role or "").strip().lower()
    return value if value in ROLES else "reviewer"


def is_bootstrap_admin(username: str) -> bool:
    """True when the username is the configured bootstrap administrator.

    The bootstrap admin always authenticates locally, even when every identity profile
    uses directory pass-through — an escape hatch that keeps the instance manageable if
    the directory is unreachable or misconfigured.
    """
    settings = get_settings()
    configured = (settings.bootstrap_admin_username or ADMIN_USERNAME).strip().lower()
    return username.strip().lower() in {configured, ADMIN_USERNAME}


async def resolve_auth_mode(db: AsyncSession, username: str) -> ResolvedAuth:
    """Decide whether a username authenticates locally or through a directory."""
    if is_bootstrap_admin(username):
        return ResolvedAuth(mode="local")

    identity = await db.scalar(
        select(Identity).where(Identity.username == username.strip())
    )
    if identity is None:
        # A case-insensitive fallback covers directories that lowercase usernames.
        identity = await db.scalar(
            select(Identity).where(Identity.username.ilike(username.strip()))
        )
    if identity is None or identity.identity_profile_id is None:
        return ResolvedAuth(mode="local", identity=identity)

    profile = await db.get(IdentityProfile, identity.identity_profile_id)
    if profile is None or not profile.is_active:
        return ResolvedAuth(mode="local", identity=identity, profile=profile)
    if profile.auth_mode != "ldap" or profile.auth_source_id is None:
        return ResolvedAuth(mode="local", identity=identity, profile=profile)

    source = await db.get(DataSource, profile.auth_source_id)
    if source is None or source.source_type != "ldap" or not source.is_active:
        logger.warning(
            "Identity profile %s points at a missing/inactive LDAP source", profile.id
        )
        return ResolvedAuth(mode="local", identity=identity, profile=profile)
    return ResolvedAuth(
        mode="ldap", profile=profile, auth_source=source, identity=identity
    )


async def authenticate_with_directory(
    db: AsyncSession, resolution: ResolvedAuth, username: str, password: str
) -> dict[str, Any]:
    """Run PTA and (optionally) auto-provision the application user. Raises PTAError."""
    assert resolution.auth_source is not None and resolution.profile is not None
    result = await pta.authenticate(
        dict(resolution.auth_source.connector_config or {}),
        resolution.auth_source.connector_secret,
        username,
        password,
        account_attr=resolution.profile.pta_username_attr,
    )
    settings = get_settings()
    identity = resolution.identity
    if identity is None:
        identity = await db.scalar(
            select(Identity).where(Identity.username == username.strip())
        )

    user = await db.scalar(select(User).where(User.username == username.strip()))
    if user is None and settings.pta_auto_provision:
        user = User(
            username=username.strip(),
            email=result.email,
            password_hash="!",  # directory users have no local password
            role=_normalize_role(settings.pta_default_role),
            is_active=True,
            identity_id=identity.id if identity else None,
            must_change_password=False,
        )
        db.add(user)
        await db.flush()
        logger.info("Auto-provisioned application user %r from directory login", username)
    elif user is None:
        raise pta.PTAError(
            "This directory user has no application account yet. Ask an administrator to "
            "create one, or enable SIA_PTA_AUTO_PROVISION."
        )
    elif identity is not None and user.identity_id is None:
        user.identity_id = identity.id
        await db.flush()
    return {"user": user, "identity": identity, "pta": result}


def pta_options(db_session: AsyncSession | None = None) -> dict[str, Any]:
    """Static auth options consumed by the login screen (no DB access)."""
    settings = get_settings()
    return {"pta_enabled": False, "auto_provision": settings.pta_auto_provision}


async def directory_login_available(db: AsyncSession) -> bool:
    """True when at least one active identity profile uses directory sign-in."""
    rows = (
        (
            await db.execute(
                select(IdentityProfile.id).where(
                    IdentityProfile.auth_mode == "ldap",
                    IdentityProfile.is_active.is_(True),
                    IdentityProfile.auth_source_id.is_not(None),
                )
            )
        )
        .scalars()
        .all()
    )
    return bool(rows)


__all__ = [
    "ADMIN_USERNAME",
    "ResolvedAuth",
    "authenticate_with_directory",
    "directory_login_available",
    "is_bootstrap_admin",
    "pta_options",
    "resolve_auth_mode",
]
