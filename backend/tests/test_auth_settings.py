"""Auth settings: DB-backed Entra SSO, write-only secret, test connection, UPN correlation."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

import app.services.entra_oidc as oidc
from app.models.identity import Identity
from app.models.user import User
from app.routers.entra_auth import _resolve_user
from app.services.auth_settings import ResolvedAuthConfig

AUTHORITY = "https://login.microsoftonline.com/tenant-1/v2.0"
OAUTH2_BASE = "https://login.microsoftonline.com/tenant-1"
CLIENT_ID = "sso-client-1"
CLIENT_SECRET = "sso-secret-value"
TENANT = "tenant-1"

AUTH_SETTINGS_KEYS = {
    "enabled",
    "tenant_id",
    "client_id",
    "has_client_secret",
    "authority",
    "redirect_url",
    "auto_provision",
    "default_role",
    "source",
    "verified_at",
    "updated_by",
    "updated_at",
    "status",
    "can_edit",
    "configured",
    "authority_url",
    "redirect_uri",
}


@pytest.fixture(autouse=True)
def _reset_oidc():
    oidc.reset()
    oidc.TRANSPORT_OVERRIDE = None
    yield
    oidc.TRANSPORT_OVERRIDE = None


def _mock_idp(
    *, token_error: str = "invalid_grant", token_status: int = 400
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/.well-known/openid-configuration"):
            return httpx.Response(
                200,
                json={
                    "issuer": AUTHORITY,
                    "authorization_endpoint": f"{OAUTH2_BASE}/oauth2/v2.0/authorize",
                    "token_endpoint": f"{OAUTH2_BASE}/oauth2/v2.0/token",
                    "jwks_uri": f"{OAUTH2_BASE}/discovery/v2.0/keys",
                },
            )
        if url.endswith("/discovery/v2.0/keys"):
            return httpx.Response(
                200, json={"keys": [{"kty": "RSA", "kid": "k", "n": "x", "e": "AQAB"}]}
            )
        if url.endswith("/oauth2/v2.0/token"):
            return httpx.Response(token_status, json={"error": token_error})
        return httpx.Response(404, json={})

    return httpx.MockTransport(handler)


def _config(**overrides: Any) -> ResolvedAuthConfig:
    values: dict[str, Any] = {
        "enabled": True,
        "tenant_id": TENANT,
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "authority": AUTHORITY,
        "redirect_url": None,
        "auto_provision": True,
        "default_role": "reviewer",
        "source": "db",
        "verified_at": None,
        "updated_by": None,
        "updated_at": None,
    }
    values.update(overrides)
    return ResolvedAuthConfig(**values)


def _payload() -> dict[str, Any]:
    return {
        "enabled": True,
        "tenant_id": TENANT,
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "authority": AUTHORITY,
        "redirect_url": None,
        "auto_provision": True,
        "default_role": "reviewer",
    }


# ---------------------------------------------------------------------------
# API surface
# ---------------------------------------------------------------------------


async def test_read_requires_authentication(client: AsyncClient) -> None:
    assert (await client.get("/api/settings/auth")).status_code == 401


async def test_writes_are_admin_only(reviewer_client: AsyncClient) -> None:
    assert (await reviewer_client.put("/api/settings/auth", json=_payload())).status_code == 403
    assert (
        await reviewer_client.post("/api/settings/auth/test", json=_payload())
    ).status_code == 403


async def test_get_defaults_to_env_when_env_is_set(
    admin_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.settings import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "entra_oidc_client_id", CLIENT_ID, raising=False)
    monkeypatch.setattr(settings, "entra_oidc_client_secret", CLIENT_SECRET, raising=False)
    monkeypatch.setattr(settings, "entra_oidc_tenant_id", TENANT, raising=False)
    response = await admin_client.get("/api/settings/auth")
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == AUTH_SETTINGS_KEYS
    assert body["source"] == "env"
    assert body["can_edit"] is False
    assert body["configured"] is True
    assert body["has_client_secret"] is True
    assert "client_secret" not in body
    assert CLIENT_SECRET not in response.text


async def test_put_creates_db_row_and_masks_secret(
    admin_client: AsyncClient, db: AsyncSession
) -> None:
    response = await admin_client.put("/api/settings/auth", json=_payload())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["source"] == "db"
    assert body["can_edit"] is True
    assert body["has_client_secret"] is True
    assert body["configured"] is True
    assert CLIENT_SECRET not in response.text

    stored = await db.scalar(text("SELECT entra_client_secret FROM auth_settings WHERE id = 1"))
    assert stored is not None
    assert CLIENT_SECRET not in stored
    assert stored.startswith("enc:v1:")

    audit = await admin_client.get("/api/audit")
    assert CLIENT_SECRET not in audit.text


async def test_db_row_wins_over_env(
    admin_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.settings import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "entra_oidc_client_id", "env-client", raising=False)
    monkeypatch.setattr(settings, "entra_oidc_tenant_id", "env-tenant", raising=False)
    monkeypatch.setattr(settings, "entra_oidc_client_secret", "env-secret", raising=False)

    payload = _payload()
    payload["client_id"] = "db-client"
    response = await admin_client.put("/api/settings/auth", json=payload)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["source"] == "db"
    assert body["client_id"] == "db-client"


async def test_put_without_secret_keeps_stored_secret(admin_client: AsyncClient) -> None:
    await admin_client.put("/api/settings/auth", json=_payload())
    update = _payload()
    update.pop("client_secret")
    update["client_id"] = "new-client-id"
    response = await admin_client.put("/api/settings/auth", json=update)
    assert response.status_code == 200, response.text
    assert response.json()["has_client_secret"] is True
    assert response.json()["client_id"] == "new-client-id"


async def test_test_connection_runs_real_round_trip(admin_client: AsyncClient) -> None:
    oidc.TRANSPORT_OVERRIDE = _mock_idp()
    response = await admin_client.post("/api/settings/auth/test", json=_payload())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True
    steps = {step["step"]: step for step in body["steps"]}
    assert set(steps) == {"discovery", "jwks", "token"}
    assert steps["discovery"]["ok"] is True
    assert steps["jwks"]["ok"] is True
    assert steps["token"]["ok"] is True
    assert CLIENT_SECRET not in response.text


async def test_test_connection_rejects_bad_secret(admin_client: AsyncClient) -> None:
    oidc.TRANSPORT_OVERRIDE = _mock_idp(token_error="invalid_client", token_status=401)
    payload = _payload()
    payload["client_secret"] = "wrong-secret"
    response = await admin_client.post("/api/settings/auth/test", json=payload)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is False
    assert body["error_code"] == "invalid_client"
    assert "wrong-secret" not in response.text


async def test_test_connection_audits_without_secret(admin_client: AsyncClient) -> None:
    oidc.TRANSPORT_OVERRIDE = _mock_idp()
    response = await admin_client.post("/api/settings/auth/test", json=_payload())
    assert response.status_code == 200, response.text
    audit = await admin_client.get("/api/audit")
    assert CLIENT_SECRET not in audit.text


# ---------------------------------------------------------------------------
# UPN / email correlation
# ---------------------------------------------------------------------------


async def test_resolve_user_correlates_by_email_when_upn_differs(db: AsyncSession) -> None:
    """A user/identity keyed by email is found when the token's UPN differs from the email."""
    identity = Identity(
        username="alice@example.com",
        email="alice@example.com",
        lifecycle_state="active",
        is_active=True,
    )
    db.add(identity)
    await db.flush()
    user = User(
        username="alice@example.com",
        email="alice@example.com",
        password_hash="!",
        role="reviewer",
        is_active=True,
        identity_id=identity.id,
    )
    db.add(user)
    await db.flush()

    mapped = {
        "username": "alice.smith@contoso.example",
        "email": "alice@example.com",
        "display_name": None,
        "first_name": None,
        "last_name": None,
    }
    found_user, found_identity = await _resolve_user(
        db, "alice.smith@contoso.example", mapped, _config()
    )
    assert found_user is not None
    assert found_user.id == user.id
    assert found_identity is not None
    assert found_identity.id == identity.id
    # No duplicate was auto-provisioned.
    assert await db.scalar(select(func.count()).select_from(User)) == 1
    assert await db.scalar(select(func.count()).select_from(Identity)) == 1


async def test_resolve_user_matches_case_insensitively(db: AsyncSession) -> None:
    identity = Identity(
        username="Bob@Example.com",
        email="bob@example.com",
        lifecycle_state="active",
        is_active=True,
    )
    db.add(identity)
    await db.flush()
    user = User(
        username="Bob@Example.com",
        email="bob@example.com",
        password_hash="!",
        role="reviewer",
        is_active=True,
        identity_id=identity.id,
    )
    db.add(user)
    await db.flush()

    mapped = {
        "username": "BOB@EXAMPLE.COM",
        "email": "BOB@EXAMPLE.COM",
        "display_name": None,
        "first_name": None,
        "last_name": None,
    }
    found_user, _ = await _resolve_user(db, "BOB@EXAMPLE.COM", mapped, _config())
    assert found_user is not None
    assert found_user.id == user.id


async def test_resolve_user_autoprovisions_when_unknown(db: AsyncSession) -> None:
    mapped = {
        "username": "new.person@contoso.example",
        "email": "new.person@contoso.example",
        "display_name": "New Person",
        "first_name": "New",
        "last_name": "Person",
    }
    user, identity = await _resolve_user(db, "new.person@contoso.example", mapped, _config())
    assert user is not None
    assert identity is not None
    assert user.username == "new.person@contoso.example"
    assert identity.username == "new.person@contoso.example"
    assert user.identity_id == identity.id


async def test_resolve_user_rejects_when_auto_provision_off(db: AsyncSession) -> None:
    mapped = {
        "username": "unknown@contoso.example",
        "email": "unknown@contoso.example",
        "display_name": None,
        "first_name": None,
        "last_name": None,
    }
    user, identity = await _resolve_user(
        db, "unknown@contoso.example", mapped, _config(auto_provision=False)
    )
    assert user is None
    assert identity is None
