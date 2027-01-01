"""Effective Microsoft Entra sign-in configuration: the DB singleton, else the environment.

Two sources, one rule: **the database row wins when it exists**. An operator who never opens
the UI sets ``SIA_ENTRA_OIDC_*`` and gets a working configuration; the Settings card then shows
it read-only ("configured by the environment") and still allows **Test connection**, because
that does not change the configuration. Saving in the UI creates the DB row, which from then on
takes precedence.

The client secret is the only field that never leaves this module's ``ResolvedAuthConfig``: it
is never serialised into an API payload, an audit entry or a log line.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.net import OutboundURLBlocked
from app.core.settings import DEFAULT_ENTRA_AUTHORITY_TEMPLATE, get_settings
from app.models.auth_settings import DEFAULT_SSO_ROLE, AuthSettings
from app.models.mixins import utcnow
from app.schemas.auth_settings import AuthSettingsIn, AuthSettingsOut
from app.services import entra_oidc

logger = logging.getLogger("simplified-iam.auth_settings")

STATUS_NOT_CONFIGURED = "not_configured"
STATUS_DISABLED = "disabled"
STATUS_UNVERIFIED = "unverified"
STATUS_VERIFIED = "verified"
STATUS_ENV = "env"

# Safe endpoints even when no secret is stored: discovery and JWKS prove the tenant is real and
# reachable, but the credential probe needs the secret.
MISSING_SECRET = "missing_secret"
NOT_CONFIGURED = "not_configured"


@dataclass(frozen=True)
class ResolvedAuthConfig:
    """Everything the SSO flow needs, resolved from either source.

    ``client_secret`` is the only place the value ever appears; it is never serialised.
    """

    enabled: bool
    tenant_id: str | None
    client_id: str | None
    client_secret: str | None
    authority: str | None
    redirect_url: str | None
    auto_provision: bool
    default_role: str
    source: str
    verified_at: datetime | None
    updated_by: str | None
    updated_at: datetime | None

    @property
    def configured(self) -> bool:
        if not self.enabled:
            return False
        return bool(self.client_id and self.client_secret and self.tenant_id)

    def authority_url(self) -> str:
        """Resolved authority (``{tenant}`` expanded, trailing slash dropped)."""
        template = self.authority or DEFAULT_ENTRA_AUTHORITY_TEMPLATE
        return template.replace("{tenant}", self.tenant_id or "").rstrip("/")

    def redirect_uri(self) -> str:
        """Redirect URI registered on the app registration (defaults to the callback)."""
        if self.redirect_url:
            return self.redirect_url
        return f"{get_settings().app_base_url.rstrip('/')}/api/auth/entra/callback"

    def scope(self) -> str:
        return "openid profile email"


@dataclass(frozen=True)
class TestStep:
    step: str
    ok: bool
    detail: str


@dataclass(frozen=True)
class TestConnectionResult:
    ok: bool
    steps: list[TestStep]
    error_code: str | None
    message: str | None
    client_verified: bool


def _env_config() -> ResolvedAuthConfig:
    env = get_settings()
    return ResolvedAuthConfig(
        enabled=env.entra_oidc_enabled is not False,
        tenant_id=env.entra_oidc_tenant_id,
        client_id=env.entra_oidc_client_id,
        client_secret=env.entra_oidc_client_secret,
        authority=env.entra_oidc_authority,
        redirect_url=env.entra_oidc_redirect_url,
        auto_provision=env.entra_oidc_auto_provision,
        default_role=env.entra_oidc_default_role or DEFAULT_SSO_ROLE,
        source="env",
        verified_at=None,
        updated_by=None,
        updated_at=None,
    )


def env_configured() -> bool:
    """True when the environment carries an Entra config (and no DB row has been saved)."""
    env = get_settings()
    return bool(env.entra_oidc_client_id and env.entra_oidc_tenant_id)


async def db_settings(db: AsyncSession) -> AuthSettings | None:
    """Return the persisted singleton, or None when nothing has been saved yet."""
    return await db.scalar(select(AuthSettings).where(AuthSettings.id == 1))


async def resolve_config(db: AsyncSession) -> ResolvedAuthConfig:
    """Resolve the effective configuration: DB row first, then the environment."""
    row = await db_settings(db)
    if row is not None:
        return ResolvedAuthConfig(
            enabled=bool(row.entra_enabled),
            tenant_id=row.entra_tenant_id,
            client_id=row.entra_client_id,
            client_secret=row.entra_client_secret,
            authority=row.entra_authority,
            redirect_url=row.entra_redirect_url,
            auto_provision=bool(row.auto_provision),
            default_role=row.default_role or DEFAULT_SSO_ROLE,
            source="db",
            verified_at=row.verified_at,
            updated_by=row.updated_by,
            updated_at=row.updated_at,
        )
    if env_configured():
        return _env_config()
    return ResolvedAuthConfig(
        enabled=False,
        tenant_id=None,
        client_id=None,
        client_secret=None,
        authority=None,
        redirect_url=None,
        auto_provision=True,
        default_role=DEFAULT_SSO_ROLE,
        source="db",
        verified_at=None,
        updated_by=None,
        updated_at=None,
    )


def config_status(config: ResolvedAuthConfig) -> str:
    """The status pill for the SSO card."""
    if config.source == "env":
        return STATUS_ENV
    if not config.configured:
        return STATUS_NOT_CONFIGURED
    if not config.enabled:
        return STATUS_DISABLED
    if config.verified_at is not None:
        return STATUS_VERIFIED
    return STATUS_UNVERIFIED


def settings_out(config: ResolvedAuthConfig) -> AuthSettingsOut:
    """Serialise a configuration without ever including the client secret."""
    return AuthSettingsOut(
        enabled=config.enabled,
        tenant_id=config.tenant_id,
        client_id=config.client_id,
        has_client_secret=bool(config.client_secret),
        authority=config.authority,
        redirect_url=config.redirect_url,
        auto_provision=config.auto_provision,
        default_role=config.default_role,
        source=config.source,
        verified_at=config.verified_at,
        updated_by=config.updated_by,
        updated_at=config.updated_at,
        status=config_status(config),
        can_edit=config.source != "env",
        configured=config.configured,
        authority_url=config.authority_url(),
        redirect_uri=config.redirect_uri(),
    )


async def apply_settings(
    db: AsyncSession,
    payload: AuthSettingsIn,
    *,
    actor: str,
    existing: AuthSettings | None = None,
) -> tuple[AuthSettings, dict[str, Any]]:
    """Create or update the singleton and return it with a change summary.

    The secret is write-only: a payload without one keeps the stored value, and the change
    summary records only that it changed (``"***"``), never the value.
    """
    row = existing if existing is not None else await db_settings(db)
    if row is None:
        row = AuthSettings(id=1)
        db.add(row)
    before = {
        "enabled": bool(row.entra_enabled),
        "tenant_id": row.entra_tenant_id,
        "client_id": row.entra_client_id,
        "authority": row.entra_authority,
        "redirect_url": row.entra_redirect_url,
        "auto_provision": bool(row.auto_provision),
        "default_role": row.default_role,
    }
    row.entra_enabled = payload.enabled
    row.entra_tenant_id = payload.tenant_id
    row.entra_client_id = payload.client_id
    row.entra_authority = payload.authority
    row.entra_redirect_url = payload.redirect_url
    row.auto_provision = payload.auto_provision
    row.default_role = payload.default_role
    row.updated_by = actor
    if payload.client_secret:
        row.entra_client_secret = payload.client_secret
    # Any configuration change invalidates a previous verification.
    row.verified_at = None
    await db.flush()

    after = {
        "enabled": bool(row.entra_enabled),
        "tenant_id": row.entra_tenant_id,
        "client_id": row.entra_client_id,
        "authority": row.entra_authority,
        "redirect_url": row.entra_redirect_url,
        "auto_provision": bool(row.auto_provision),
        "default_role": row.default_role,
    }
    changes: dict[str, Any] = {}
    for key in before:
        if before[key] != after[key]:
            changes[key] = {"before": before[key], "after": after[key]}
    if payload.client_secret:
        changes["client_secret"] = "***"
    return row, changes


def apply_to_config(config: ResolvedAuthConfig, payload: AuthSettingsIn) -> ResolvedAuthConfig:
    """Overlay an unsaved payload onto the effective config (test connection).

    The modal tests *what the operator typed*, not what is persisted. A payload without a
    secret keeps the stored one.
    """
    return replace(
        config,
        enabled=payload.enabled,
        tenant_id=payload.tenant_id or config.tenant_id,
        client_id=payload.client_id or config.client_id,
        client_secret=payload.client_secret or config.client_secret,
        authority=payload.authority or config.authority,
        redirect_url=payload.redirect_url or config.redirect_url,
        auto_provision=payload.auto_provision,
        default_role=payload.default_role,
    )


def _step(step: str, ok: bool, detail: str) -> TestStep:
    return TestStep(step=step, ok=ok, detail=detail)


def _fail(
    steps: list[TestStep],
    error_code: str,
    message: str,
) -> TestConnectionResult:
    return TestConnectionResult(
        ok=False, steps=steps, error_code=error_code, message=message, client_verified=False
    )


def _safe_detail(exc: BaseException) -> str:
    """A non-sensitive one-liner for the failure (the real error goes to the log)."""
    logger.warning("Entra auth test failed: %s", exc)
    return "The request could not be completed."


async def test_connection(config: ResolvedAuthConfig) -> TestConnectionResult:
    """Run a real IdP round-trip: discovery → JWKS → token-endpoint credential probe."""
    steps: list[TestStep] = []
    if not config.tenant_id or not config.client_id:
        return _fail(
            [_step("configuration", False, "Tenant ID and client ID are required")],
            NOT_CONFIGURED,
            "Provide the tenant ID and client ID before testing.",
        )
    if not config.client_secret:
        return _fail(
            [_step("configuration", False, "Client secret is required")],
            MISSING_SECRET,
            "Provide the client secret before testing.",
        )
    authority = config.authority_url()
    redirect_uri = config.redirect_uri()

    try:
        document = await entra_oidc.discover(authority)
        steps.append(_step("discovery", True, "Tenant discovery document fetched"))
    except (entra_oidc.OIDCError, OutboundURLBlocked) as exc:
        return _fail(
            [*steps, _step("discovery", False, str(exc.message))],
            getattr(exc, "code", "discovery_failed"),
            "Could not read the tenant discovery document.",
        )
    except Exception as exc:  # noqa: BLE001 - a network failure must not 500 the admin UI
        return _fail(
            [*steps, _step("discovery", False, _safe_detail(exc))],
            "discovery_failed",
            "Could not reach the tenant discovery endpoint.",
        )

    try:
        await entra_oidc.fetch_jwks(str(document.get("jwks_uri") or ""))
        steps.append(_step("jwks", True, "Signing keys fetched"))
    except (entra_oidc.OIDCError, OutboundURLBlocked) as exc:
        return _fail(
            [*steps, _step("jwks", False, str(exc.message))],
            getattr(exc, "code", "jwks_failed"),
            "Could not read the identity provider signing keys.",
        )
    except Exception as exc:  # noqa: BLE001
        return _fail(
            [*steps, _step("jwks", False, _safe_detail(exc))],
            "jwks_failed",
            "Could not reach the signing keys endpoint.",
        )

    try:
        probe = await entra_oidc.probe_token_endpoint(
            authority=authority,
            client_id=config.client_id or "",
            client_secret=config.client_secret or "",
            redirect_uri=redirect_uri,
        )
    except (entra_oidc.OIDCError, OutboundURLBlocked) as exc:
        return _fail(
            [*steps, _step("token", False, str(exc.message))],
            getattr(exc, "code", "token_probe_failed"),
            "Could not verify the client credentials.",
        )
    except Exception as exc:  # noqa: BLE001
        return _fail(
            [*steps, _step("token", False, _safe_detail(exc))],
            "token_probe_failed",
            "Could not reach the token endpoint.",
        )
    steps.append(_step("token", probe["ok"], probe["detail"]))
    ok = bool(probe["ok"])
    error_code = None if ok else (probe.get("error") or "token_probe_failed")
    message = None if ok else "Client credentials were rejected."
    return TestConnectionResult(
        ok=ok, steps=steps, error_code=error_code, message=message, client_verified=ok
    )


async def apply_verification(
    db: AsyncSession, actor: str, candidate: ResolvedAuthConfig
) -> AuthSettings | None:
    """Stamp ``verified_at`` when a successful test used the persisted configuration."""
    row = await db_settings(db)
    if row is None:
        return None
    if (
        row.entra_client_id == candidate.client_id
        and row.entra_tenant_id == candidate.tenant_id
        and (row.entra_authority or None) == (candidate.authority or None)
    ):
        row.verified_at = utcnow()
        row.updated_by = row.updated_by or actor
        await db.flush()
        return row
    return None
