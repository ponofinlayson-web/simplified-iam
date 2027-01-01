"""Microsoft Entra ID single sign-on endpoints: start, callback, providers."""

from __future__ import annotations

import logging
import secrets
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.core.security import create_session_token
from app.core.settings import get_settings
from app.db import get_db
from app.models.identity import Identity
from app.models.identity_profile import IdentityProfile
from app.models.user import ROLES, User
from app.services import entra_oidc
from app.services.auth_settings import ResolvedAuthConfig, resolve_config

logger = logging.getLogger("simplified-iam.entra_auth")

router = APIRouter(prefix="/api/auth", tags=["auth"])

CLIENT_ERROR_PAGE = "/login?error=entra"


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    return (
        forwarded.split(",")[0].strip()
        if forwarded
        else (request.client.host if request.client else "unknown")
    )


def _normalized_role(role: str | None) -> str:
    value = (role or "").strip().lower()
    return value if value in ROLES else "reviewer"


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


def _redirect_error(code: str) -> RedirectResponse:
    """Send the browser back to the login page with a short, non-sensitive error code."""
    return RedirectResponse(url=f"{CLIENT_ERROR_PAGE}&code={code}", status_code=302)


async def _has_pta_profiles(db: AsyncSession) -> bool:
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


@router.get("/providers")
async def auth_providers(
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    """Public: which sign-in methods this instance offers (drives the login page)."""
    config = await resolve_config(db)
    return {
        "local": True,
        "entra": config.configured,
        "pta_hint": await _has_pta_profiles(db),
        "auto_provision": config.auto_provision,
    }


@router.get("/entra/login")
async def entra_login(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> RedirectResponse:
    """Start the Microsoft sign-in flow: state + nonce + PKCE, then redirect to the IdP."""
    settings = get_settings()
    config = await resolve_config(db)
    if not config.configured:
        return _redirect_error("not_configured")
    attempt = entra_oidc.LoginAttempt(
        state=secrets.token_urlsafe(32),
        nonce=secrets.token_urlsafe(32),
        verifier=entra_oidc.generate_code_verifier(),
    )
    url = entra_oidc.build_authorize_url(
        attempt,
        client_id=config.client_id or "",
        authority=config.authority_url(),
        redirect_uri=config.redirect_uri(),
        scope=config.scope(),
    )
    response = RedirectResponse(url, status_code=302)
    response.set_cookie(
        key=entra_oidc.STATE_COOKIE,
        value=entra_oidc.encode_attempt_cookie(attempt),
        max_age=entra_oidc.STATE_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        secure=settings.is_production,
        path="/api/auth/entra",
    )
    return response


@router.get("/entra/callback")
async def entra_callback(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Response:
    """Complete the Microsoft sign-in flow and issue the application session."""
    config = await resolve_config(db)
    if not config.configured:
        return _redirect_error("not_configured")
    if request.query_params.get("error"):
        logger.info(
            "Entra sign-in returned an error from the provider: %s",
            request.query_params.get("error_code") or request.query_params.get("error"),
        )
        return _redirect_error("provider_error")
    attempt = entra_oidc.decode_attempt_cookie(request.cookies.get(entra_oidc.STATE_COOKIE))
    if attempt is None:
        return _redirect_error("state_missing")
    if not entra_oidc.constant_time_equals(request.query_params.get("state", ""), attempt.state):
        return _redirect_error("state_mismatch")
    if entra_oidc.is_used(attempt.state):
        return _redirect_error("state_replayed")
    code = request.query_params.get("code", "")
    if not code:
        return _redirect_error("missing_code")
    entra_oidc.mark_used(attempt.state)
    authority = config.authority_url()
    try:
        tokens = await entra_oidc.exchange_code(
            code,
            client_id=config.client_id or "",
            client_secret=config.client_secret or "",
            redirect_uri=config.redirect_uri(),
            code_verifier=attempt.verifier,
            authority=authority,
        )
        document = await entra_oidc.discover(authority)
        keys = await entra_oidc.fetch_jwks(str(document.get("jwks_uri") or ""))
        claims = entra_oidc.verify_id_token(
            str(tokens.get("id_token") or ""),
            authority=authority,
            client_id=config.client_id or "",
            nonce=attempt.nonce,
            jwks=keys,
        )
    except entra_oidc.OIDCError as exc:
        logger.info("Entra sign-in failed (%s)", exc.code)
        return _redirect_error(exc.code)
    mapped = entra_oidc.map_identity(claims)
    username = entra_oidc.resolve_identity(mapped["username"], mapped["email"])
    if not username:
        return _redirect_error("no_identity")
    user, identity = await _resolve_user(db, username, mapped, config)
    if user is None:
        logger.info("Entra sign-in rejected for %r: no application user", username)
        return _redirect_error("unknown_user")
    if not user.is_active:
        return _redirect_error("inactive_user")
    response = RedirectResponse(url="/auth/entra/callback", status_code=302)
    _set_session_cookie(
        response, create_session_token(user_id=user.id, username=user.username, role=user.role)
    )
    response.delete_cookie(entra_oidc.STATE_COOKIE, path="/api/auth/entra")
    await append_audit(
        db,
        actor=user.username,
        action="entra_login_success",
        entity_type="user",
        entity_id=user.id,
        details={
            "username": user.username,
            "role": user.role,
            "identity_id": identity.id if identity else None,
            "auth_mode": "entra_oidc",
        },
        ip_address=_client_ip(request),
    )
    await db.commit()
    return response


_NAME_COLUMNS = ("display_name", "first_name", "last_name")
_NAME_MAX_LENGTH = 255


def _fill_missing_name(identity: Identity | None, mapped: dict[str, Any]) -> None:
    """Fill an SSO identity's empty name fields from the ID token; never overwrite one.

    A directory sync creates identities with a username only (an identity profile that maps no
    display name leaves it empty), and the top bar / reviewer lists show ``display_name`` with
    the login as fallback. The token is the one place the person's name is known at sign-in.
    A token without a name claim leaves the fields empty for the directory / sync to supply.
    """
    if identity is None:
        return
    for column in _NAME_COLUMNS:
        value = mapped.get(column)
        if value and not getattr(identity, column):
            setattr(identity, column, value[:_NAME_MAX_LENGTH])


def _correlation_keys(username: str, mapped: dict[str, Any]) -> list[str]:
    """Ordered, deduplicated, case-folded candidate keys for SSO correlation.

    Entra normally sets the UPN and email to the same value, but not always. When they differ a
    user or identity may have been created keyed by *either* one (the Entra source connector
    keys ``identity.username`` by UPN, while an HR feed or a manual entry may key by email), so
    a single-key lookup would miss and auto-provision a duplicate. Both values are tried, most
    specific (UPN) first.
    """
    keys: list[str] = []
    for raw in (mapped.get("username"), mapped.get("email"), username):
        key = (raw or "").strip().lower()
        if key and key not in keys:
            keys.append(key)
    return keys


async def _resolve_user(
    db: AsyncSession,
    username: str,
    mapped: dict[str, Any],
    config: ResolvedAuthConfig,
) -> tuple[User | None, Identity | None]:
    """Find (or auto-provision) the application user for an SSO identity.

    Correlation matches both ``User`` and ``Identity`` independently against the candidate keys
    ([UPN, email]), trying ``username`` first and then ``email``, case-insensitively. With
    ``auto_provision`` (default true) a matching identity gets a user row on first sign-in, and
    an unknown user gets a placeholder identity plus user; set it to false to reject unknown
    users.
    """
    keys = _correlation_keys(username, mapped)
    normalized = username.strip()

    user: User | None = None
    identity: Identity | None = None
    for key in keys:
        user = await db.scalar(select(User).where(func.lower(User.username) == key))
        if user is not None:
            break
    for key in keys:
        identity = await db.scalar(select(Identity).where(func.lower(Identity.username) == key))
        if identity is not None:
            break
    if user is None:
        for key in keys:
            user = await db.scalar(select(User).where(func.lower(User.email) == key))
            if user is not None:
                break
    if identity is None:
        for key in keys:
            identity = await db.scalar(select(Identity).where(func.lower(Identity.email) == key))
            if identity is not None:
                break

    if user is not None:
        if identity is not None and user.identity_id is None:
            user.identity_id = identity.id
        # Name only the identity this user is linked to: an identity found by e-mail while the
        # user row links another one is not this user's identity, so it is left alone.
        if identity is not None and user.identity_id == identity.id:
            _fill_missing_name(identity, mapped)
        await db.flush()
        return user, identity
    if not config.auto_provision:
        return None, identity
    role = _normalized_role(config.default_role)
    if identity is None:
        identity = Identity(
            username=normalized,
            email=mapped.get("email"),
            display_name=(mapped.get("display_name") or "")[:_NAME_MAX_LENGTH] or None,
            first_name=(mapped.get("first_name") or "")[:_NAME_MAX_LENGTH] or None,
            last_name=(mapped.get("last_name") or "")[:_NAME_MAX_LENGTH] or None,
            lifecycle_state="active",
            is_active=True,
        )
        db.add(identity)
        await db.flush()
    else:
        _fill_missing_name(identity, mapped)
    user = User(
        username=normalized,
        email=mapped.get("email"),
        password_hash="!",  # SSO users have no local password
        role=role,
        is_active=True,
        identity_id=identity.id,
        must_change_password=False,
    )
    db.add(user)
    await db.flush()
    return user, identity
