"""Entra OIDC single sign-on tests: crypto, PKCE, state, token exchange and the full flow."""

from __future__ import annotations

import base64
import hashlib
import json
import time
from typing import Any

import httpx
import jwt as pyjwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

import app.services.entra_oidc as oidc

AUTHORITY = "https://login.microsoftonline.com/tenant-1/v2.0"
OAUTH2_BASE = "https://login.microsoftonline.com/tenant-1"
CLIENT_ID = "sso-client-1"
CLIENT_SECRET = "sso-secret-value"
TENANT = "tenant-1"


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


@pytest.fixture
def signing_key() -> dict[str, Any]:
    """A fresh RSA keypair and its JWK."""
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = private_key.public_key().public_numbers()
    jwk = {
        "kty": "RSA",
        "use": "sig",
        "alg": "RS256",
        "kid": "test-key-1",
        "n": _b64url(public.n.to_bytes((public.n.bit_length() + 7) // 8, "big")),
        "e": _b64url(public.e.to_bytes((public.e.bit_length() + 7) // 8, "big")),
    }
    return {"private": private_key, "jwk": jwk}


def issue_id_token(
    signing_key: dict[str, Any],
    *,
    claims: dict[str, Any] | None = None,
    algorithm: str = "RS256",
    kid: str | None = "test-key-1",
    nonce: str | None = None,
) -> str:
    payload: dict[str, Any] = {
        "iss": f"https://login.microsoftonline.com/{TENANT}/v2.0",
        "sub": "user-sub-1",
        "aud": CLIENT_ID,
        "exp": int(time.time()) + 3600,
        "iat": int(time.time()),
        "nbf": int(time.time()) - 10,
        "email": "alice@contoso.example",
        "preferred_username": "alice@contoso.example",
        "name": "Alice Doe",
        "given_name": "Alice",
        "family_name": "Doe",
        **(claims or {}),
    }
    if nonce is not None:
        payload["nonce"] = nonce
    return pyjwt.encode(payload, signing_key["private"], algorithm=algorithm, headers={"kid": kid})


def mock_idp(
    signing_key: dict[str, Any],
    *,
    id_token: str | None = None,
    token_status: int = 200,
    jwks_status: int = 200,
    discovery_status: int = 200,
) -> httpx.MockTransport:
    """A miniature OIDC identity provider for the back-channel calls."""

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/.well-known/openid-configuration"):
            if discovery_status >= 400:
                return httpx.Response(discovery_status, json={"error": "nope"})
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
            if jwks_status >= 400:
                return httpx.Response(jwks_status, json={})
            return httpx.Response(200, json={"keys": [signing_key["jwk"]]})
        if url.endswith("/oauth2/v2.0/token"):
            if token_status >= 400:
                return httpx.Response(
                    token_status,
                    json={"error": "invalid_grant", "error_description": "AADSTS bad code"},
                )
            return httpx.Response(200, json={"id_token": id_token or issue_id_token(signing_key)})
        return httpx.Response(404, json={})

    return httpx.MockTransport(handler)


@pytest.fixture(autouse=True)
def _reset_oidc_state():
    oidc.reset()
    oidc.TRANSPORT_OVERRIDE = None
    yield
    oidc.reset()
    oidc.TRANSPORT_OVERRIDE = None


@pytest.fixture
def sso_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Enable SSO with a known client/tenant."""
    from app.core.settings import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "entra_oidc_client_id", CLIENT_ID, raising=False)
    monkeypatch.setattr(settings, "entra_oidc_client_secret", CLIENT_SECRET, raising=False)
    monkeypatch.setattr(settings, "entra_oidc_tenant_id", TENANT, raising=False)
    monkeypatch.setattr(settings, "entra_oidc_authority", AUTHORITY, raising=False)
    monkeypatch.setattr(settings, "app_base_url", "http://testserver", raising=False)
    monkeypatch.setattr(settings, "entra_oidc_auto_provision", True, raising=False)
    monkeypatch.setattr(settings, "entra_oidc_default_role", "reviewer", raising=False)


@pytest.fixture
def sso_client(client: Any, sso_settings: None, signing_key: dict[str, Any]) -> Any:
    """Test client wired to the mock identity provider."""
    oidc.TRANSPORT_OVERRIDE = mock_idp(signing_key)
    return client


def test_pkce_verifier_and_challenge_are_rfc7636_compliant() -> None:
    verifier = oidc.generate_code_verifier()
    assert 43 <= len(verifier) <= 128
    challenge = oidc.code_challenge(verifier)
    expected = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
    assert challenge == expected


def test_authorize_url_carries_state_nonce_and_pkce() -> None:
    attempt = oidc.LoginAttempt(state="state-1", nonce="nonce-1", verifier="v" * 43)
    url = oidc.build_authorize_url(
        attempt,
        client_id=CLIENT_ID,
        authority=AUTHORITY,
        redirect_uri="http://testserver/api/auth/entra/callback",
        scope="openid profile email",
    )
    params = dict(httpx.Request("GET", url).url.params)
    assert params["client_id"] == CLIENT_ID
    assert params["response_type"] == "code"
    assert params["code_challenge_method"] == "S256"
    assert params["code_challenge"] == oidc.code_challenge(attempt.verifier)
    assert params["nonce"] == "nonce-1"
    # The provider only ever sees the raw state; the signed copy stays in the httpOnly cookie.
    assert params["state"] == attempt.state


def test_attempt_cookie_roundtrip_and_tamper_detection() -> None:
    attempt = oidc.LoginAttempt(state="state-1", nonce="nonce-1", verifier="v" * 43)
    cookie = oidc.encode_attempt_cookie(attempt)
    decoded = oidc.decode_attempt_cookie(cookie)
    assert decoded is not None
    assert decoded.state == attempt.state
    assert decoded.nonce == attempt.nonce
    assert decoded.verifier == attempt.verifier

    tampered = cookie[:-2] + ("aa" if cookie[-2:] != "aa" else "bb")
    assert oidc.decode_attempt_cookie(tampered) is None

    state, nonce, verifier, stamp, _ = cookie.split(".")
    forged = f"{state}.{nonce}.{verifier}.{stamp}.{'0' * 64}"
    assert oidc.decode_attempt_cookie(forged) is None


def test_attempt_cookie_expires_after_the_ttl() -> None:
    attempt = oidc.LoginAttempt(state="s", nonce="n", verifier="v" * 43)
    cookie = oidc.encode_attempt_cookie(attempt)
    state, nonce, verifier, _, signature = cookie.split(".")
    stale_stamp = str(int(time.time()) - oidc.STATE_TTL_SECONDS * 2)
    payload = f"{state}.{nonce}.{verifier}.{stale_stamp}"
    stale_signature = (
        __import__("hmac")
        .new(
            __import__("app.core.settings", fromlist=["get_settings"])
            .get_settings()
            .secret_key.encode(),
            payload.encode(),
            hashlib.sha256,
        )
        .hexdigest()
    )
    stale = f"{payload}.{stale_signature}"
    assert stale_signature != signature
    assert oidc.decode_attempt_cookie(stale) is None


def test_state_is_single_use() -> None:
    assert oidc.is_used("state-1") is False
    oidc.mark_used("state-1")
    assert oidc.is_used("state-1") is True


async def test_exchange_code_posts_pkce_verifier_and_secret() -> None:
    bodies: list[bytes] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/token"):
            bodies.append(request.read())
            return httpx.Response(200, json={"id_token": "header.payload.sig"})
        return httpx.Response(404)

    oidc.TRANSPORT_OVERRIDE = httpx.MockTransport(handler)
    payload = await oidc.exchange_code(
        "code-1",
        client_id=CLIENT_ID,
        client_secret=CLIENT_SECRET,
        redirect_uri="http://testserver/api/auth/entra/callback",
        code_verifier="v" * 43,
        authority=AUTHORITY,
    )
    assert payload["id_token"] == "header.payload.sig"
    body = bodies[0].decode()
    assert "grant_type=authorization_code" in body
    assert "code_verifier=" in body
    assert f"client_id={CLIENT_ID}" in body
    assert f"client_secret={CLIENT_SECRET}" in body


async def test_exchange_code_rejects_a_bad_grant() -> None:
    oidc.TRANSPORT_OVERRIDE = httpx.MockTransport(
        lambda request: httpx.Response(400, json={"error": "invalid_grant"})
    )
    with pytest.raises(oidc.OIDCError) as caught:
        await oidc.exchange_code(
            "bad-code",
            client_id=CLIENT_ID,
            client_secret=CLIENT_SECRET,
            redirect_uri="http://testserver/api/auth/entra/callback",
            code_verifier="v" * 43,
            authority=AUTHORITY,
        )
    assert caught.value.code == "token_exchange_failed"
    assert CLIENT_SECRET not in str(caught.value)


def test_verify_id_token_happy_path(signing_key: dict[str, Any]) -> None:
    token = issue_id_token(signing_key, nonce="nonce-1")
    claims = oidc.verify_id_token(
        token,
        authority=AUTHORITY,
        client_id=CLIENT_ID,
        nonce="nonce-1",
        jwks=[signing_key["jwk"]],
    )
    assert claims["preferred_username"] == "alice@contoso.example"
    assert claims["sub"] == "user-sub-1"


def test_verify_id_token_rejects_a_bad_signature(signing_key: dict[str, Any]) -> None:
    token = issue_id_token(signing_key, nonce="nonce-1")
    other_jwk = dict(signing_key["jwk"])
    other_jwk["n"] = _b64url(b"not-the-same-modulus-xxxxxxxxxxxxxxxxxxxxxxxxxx")
    with pytest.raises(oidc.OIDCError) as caught:
        oidc.verify_id_token(
            token,
            authority=AUTHORITY,
            client_id=CLIENT_ID,
            nonce="nonce-1",
            jwks=[other_jwk],
        )
    assert caught.value.code in {"invalid_id_token", "invalid_signature"}


def test_verify_id_token_rejects_wrong_audience(signing_key: dict[str, Any]) -> None:
    token = issue_id_token(signing_key, claims={"aud": "someone-else"}, nonce="nonce-1")
    with pytest.raises(oidc.OIDCError) as caught:
        oidc.verify_id_token(
            token,
            authority=AUTHORITY,
            client_id=CLIENT_ID,
            nonce="nonce-1",
            jwks=[signing_key["jwk"]],
        )
    assert caught.value.code == "invalid_audience"


def test_verify_id_token_rejects_wrong_issuer(signing_key: dict[str, Any]) -> None:
    token = issue_id_token(signing_key, claims={"iss": "https://evil.example/v2.0"})
    with pytest.raises(oidc.OIDCError) as caught:
        oidc.verify_id_token(
            token,
            authority=AUTHORITY,
            client_id=CLIENT_ID,
            nonce="nonce-1",
            jwks=[signing_key["jwk"]],
        )
    assert caught.value.code == "invalid_issuer"


def test_verify_id_token_rejects_expired_token(signing_key: dict[str, Any]) -> None:
    token = issue_id_token(
        signing_key,
        claims={"exp": int(time.time()) - 1000, "iat": int(time.time()) - 2000},
        nonce="nonce-1",
    )
    with pytest.raises(oidc.OIDCError) as caught:
        oidc.verify_id_token(
            token,
            authority=AUTHORITY,
            client_id=CLIENT_ID,
            nonce="nonce-1",
            jwks=[signing_key["jwk"]],
        )
    assert caught.value.code == "expired_token"


def test_verify_id_token_rejects_alg_none(signing_key: dict[str, Any]) -> None:
    header = {"alg": "none", "typ": "JWT", "kid": "test-key-1"}
    payload = {
        "iss": AUTHORITY,
        "sub": "x",
        "aud": CLIENT_ID,
        "exp": int(time.time()) + 1000,
        "iat": int(time.time()),
        "nonce": "nonce-1",
    }
    token = _b64url(json.dumps(header).encode()) + "." + _b64url(json.dumps(payload).encode()) + "."
    with pytest.raises(oidc.OIDCError) as caught:
        oidc.verify_id_token(
            token,
            authority=AUTHORITY,
            client_id=CLIENT_ID,
            nonce="nonce-1",
            jwks=[signing_key["jwk"]],
        )
    assert caught.value.code == "invalid_id_token"


def test_verify_id_token_rejects_unknown_kid(signing_key: dict[str, Any]) -> None:
    token = issue_id_token(signing_key, kid="unknown-kid", nonce="nonce-1")
    with pytest.raises(oidc.OIDCError) as caught:
        oidc.verify_id_token(
            token,
            authority=AUTHORITY,
            client_id=CLIENT_ID,
            nonce="nonce-1",
            jwks=[signing_key["jwk"]],
        )
    assert caught.value.code == "invalid_id_token"


def test_verify_id_token_rejects_a_nonce_mismatch(signing_key: dict[str, Any]) -> None:
    token = issue_id_token(signing_key, nonce="other-nonce")
    with pytest.raises(oidc.OIDCError) as caught:
        oidc.verify_id_token(
            token,
            authority=AUTHORITY,
            client_id=CLIENT_ID,
            nonce="nonce-1",
            jwks=[signing_key["jwk"]],
        )
    assert caught.value.code == "invalid_nonce"


def test_map_identity_prefers_preferred_username() -> None:
    mapped = oidc.map_identity(
        {
            "preferred_username": "alice@contoso.example",
            "email": "alice@work.example",
            "name": "Alice Doe",
            "given_name": "Alice",
            "family_name": "Doe",
        }
    )
    assert mapped["username"] == "alice@contoso.example"
    assert mapped["email"] == "alice@work.example"


def test_map_identity_falls_back_to_email_and_upn() -> None:
    assert oidc.map_identity({"email": "bob@example.com"})["username"] == "bob@example.com"
    assert oidc.map_identity({"upn": "cara@example.com"})["username"] == "cara@example.com"
    assert oidc.map_identity({})["username"] is None


def test_resolve_identity() -> None:
    assert oidc.resolve_identity("alice", "alice@example.com") == "alice"
    assert oidc.resolve_identity(None, "alice@example.com") == "alice@example.com"
    assert oidc.resolve_identity("  ", None) == ""


async def test_discover_and_jwks_are_cached(signing_key: dict[str, Any]) -> None:
    calls = {"discovery": 0, "jwks": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if "openid-configuration" in str(request.url):
            calls["discovery"] += 1
            return httpx.Response(
                200,
                json={"issuer": AUTHORITY, "jwks_uri": f"{OAUTH2_BASE}/discovery/v2.0/keys"},
            )
        calls["jwks"] += 1
        return httpx.Response(200, json={"keys": [signing_key["jwk"]]})

    oidc.TRANSPORT_OVERRIDE = httpx.MockTransport(handler)
    first = await oidc.discover(AUTHORITY)
    second = await oidc.discover(AUTHORITY)
    keys = await oidc.fetch_jwks(str(first["jwks_uri"]))
    keys_again = await oidc.fetch_jwks(str(first["jwks_uri"]))
    assert first == second
    assert keys == keys_again == [signing_key["jwk"]]
    assert calls == {"discovery": 1, "jwks": 1}


async def test_discover_failure_is_typed_and_non_leaking() -> None:
    oidc.TRANSPORT_OVERRIDE = httpx.MockTransport(
        lambda request: httpx.Response(500, json={"error": "boom"})
    )
    with pytest.raises(oidc.OIDCError) as caught:
        await oidc.discover(AUTHORITY)
    assert caught.value.code == "discovery_failed"
    assert "boom" not in str(caught.value)


async def test_discover_refuses_a_private_authority(monkeypatch) -> None:
    """The discovery document is a user-supplied URL, so it goes through the SSRF guard."""
    from app.core import net
    from app.core.net import OutboundURLBlocked

    monkeypatch.setattr(net, "_resolve_all", lambda host: ("127.0.0.1",))
    seen: list[httpx.Request] = []
    oidc.TRANSPORT_OVERRIDE = httpx.MockTransport(
        lambda request: (seen.append(request), httpx.Response(200, json={}))[1]
    )
    try:
        with pytest.raises(OutboundURLBlocked):
            await oidc.discover("https://evil.example/v2.0")
    finally:
        oidc.TRANSPORT_OVERRIDE = None
    assert seen == []


async def test_jwks_uri_pointing_at_metadata_endpoint_is_refused(monkeypatch) -> None:
    """A provider-supplied jwks_uri must not be able to aim the server at an internal address."""
    from app.core import net
    from app.core.net import OutboundURLBlocked

    monkeypatch.setattr(net, "_resolve_all", lambda host: ("169.254.169.254",))
    with pytest.raises(OutboundURLBlocked):
        await oidc.fetch_jwks("https://metadata.example/latest/meta-data")


async def test_exchange_refuses_a_private_token_endpoint(monkeypatch) -> None:
    """The client secret is never posted to a refused authority."""
    from app.core import net
    from app.core.net import OutboundURLBlocked

    monkeypatch.setattr(net, "_resolve_all", lambda host: ("10.0.0.1",))
    with pytest.raises(OutboundURLBlocked):
        await oidc.exchange_code(
            "code-1",
            client_id=CLIENT_ID,
            client_secret="secret-value",
            redirect_uri="http://testserver/api/auth/entra/callback",
            code_verifier="v" * 43,
            authority="https://internal.example/v2.0",
        )


def test_signing_key_jwk_matches_private_key(signing_key: dict[str, Any]) -> None:
    """The JWK in the fixture must open the tokens issued by the private key."""
    token = issue_id_token(signing_key)
    public = signing_key["private"].public_key()
    pem = public.public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    claims = pyjwt.decode(token, key=pem, algorithms=["RS256"], audience=CLIENT_ID)
    assert claims["aud"] == CLIENT_ID


# ---------------------------------------------------------------------------
# Full-flow tests through the API (login → callback → session)
# ---------------------------------------------------------------------------


async def test_providers_endpoint_advertises_entra(sso_client: Any) -> None:
    response = await sso_client.get("/api/auth/providers")
    payload = response.json()
    assert payload["entra"] is True
    assert payload["local"] is True


async def test_login_endpoint_sets_httpOnly_state_cookie_and_redirects(sso_client: Any) -> None:
    response = await sso_client.get("/api/auth/entra/login", follow_redirects=False)
    assert response.status_code == 302
    location = response.headers["location"]
    assert location.startswith(f"{OAUTH2_BASE}/oauth2/v2.0/authorize")
    assert "code_challenge_method=S256" in location
    assert "code_challenge=" in location
    assert "nonce=" in location
    cookie_header = response.headers["set-cookie"]
    assert "HttpOnly" in cookie_header
    assert "samesite=lax" in cookie_header.lower()


async def test_login_endpoint_reports_not_configured(
    client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.settings import get_settings

    monkeypatch.setattr(get_settings(), "entra_oidc_client_id", None, raising=False)
    response = await client.get("/api/auth/entra/login", follow_redirects=False)
    assert response.status_code == 302
    assert "code=not_configured" in response.headers["location"]


async def test_login_endpoint_refuses_when_sso_is_switched_off(
    client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SIA_ENTRA_OIDC_ENABLED=false keeps the credentials but refuses the flow."""
    from app.core.settings import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "entra_oidc_client_id", "client-1", raising=False)
    monkeypatch.setattr(settings, "entra_oidc_client_secret", "secret-value", raising=False)
    monkeypatch.setattr(settings, "entra_oidc_tenant_id", "contoso.onmicrosoft.com", raising=False)
    monkeypatch.setattr(settings, "entra_oidc_enabled", False, raising=False)
    response = await client.get("/api/auth/entra/login", follow_redirects=False)
    assert response.status_code == 302
    assert "code=not_configured" in response.headers["location"]
    providers = await client.get("/api/auth/providers")
    assert providers.json()["entra"] is False


async def test_callback_rejects_missing_state_cookie(sso_client: Any) -> None:
    response = await sso_client.get(
        "/api/auth/entra/callback?code=abc&state=whatever", follow_redirects=False
    )
    assert response.status_code == 302
    assert "code=state_missing" in response.headers["location"]


async def test_callback_rejects_state_mismatch(sso_client: Any) -> None:
    await sso_client.get("/api/auth/entra/login", follow_redirects=False)
    response = await sso_client.get(
        "/api/auth/entra/callback?code=abc&state=totally-different", follow_redirects=False
    )
    assert response.status_code == 302
    assert "code=state_mismatch" in response.headers["location"]


async def test_callback_rejects_replayed_state(
    sso_client: Any, signing_key: dict[str, Any]
) -> None:
    login = await sso_client.get("/api/auth/entra/login", follow_redirects=False)
    state_cookie = login.cookies["sia_entra_state"]
    attempt = oidc.decode_attempt_cookie(state_cookie)
    assert attempt is not None
    oidc.TRANSPORT_OVERRIDE = mock_idp(
        signing_key, id_token=issue_id_token(signing_key, nonce=attempt.nonce)
    )
    first = await sso_client.get(
        f"/api/auth/entra/callback?code=good&state={attempt.state}", follow_redirects=False
    )
    assert first.headers["location"] == "/auth/entra/callback"
    # Replay the exact same URL *with the original cookie* to prove state is single-use.
    replay = await sso_client.get(
        f"/api/auth/entra/callback?code=good&state={attempt.state}",
        follow_redirects=False,
        headers={"cookie": f"sia_entra_state={state_cookie}"},
    )
    assert replay.status_code == 302
    assert "code=state_replayed" in replay.headers["location"]


async def test_callback_rejects_a_token_for_another_nonce(
    sso_client: Any, signing_key: dict[str, Any]
) -> None:
    login = await sso_client.get("/api/auth/entra/login", follow_redirects=False)
    attempt = oidc.decode_attempt_cookie(login.cookies["sia_entra_state"])
    assert attempt is not None
    oidc.TRANSPORT_OVERRIDE = mock_idp(
        signing_key, id_token=issue_id_token(signing_key, nonce="attacker-nonce")
    )
    response = await sso_client.get(
        f"/api/auth/entra/callback?code=good&state={attempt.state}", follow_redirects=False
    )
    assert "code=invalid_nonce" in response.headers["location"]
    assert "sia_session" not in response.cookies


async def test_callback_happy_path_creates_session_and_audits(
    sso_client: Any, signing_key: dict[str, Any], db: Any
) -> None:
    login = await sso_client.get("/api/auth/entra/login", follow_redirects=False)
    attempt = oidc.decode_attempt_cookie(login.cookies["sia_entra_state"])
    assert attempt is not None
    oidc.TRANSPORT_OVERRIDE = mock_idp(
        signing_key, id_token=issue_id_token(signing_key, nonce=attempt.nonce)
    )
    response = await sso_client.get(
        f"/api/auth/entra/callback?code=good-code&state={attempt.state}", follow_redirects=False
    )
    assert response.status_code == 302
    assert response.headers["location"] == "/auth/entra/callback"
    assert "sia_session" in response.cookies
    me = (await sso_client.get("/api/auth/me")).json()
    assert me["username"] == "alice@contoso.example"
    assert me["role"] == "reviewer"
    from sqlalchemy import select

    from app.models.audit import AuditEntry

    entries = (
        (await db.execute(select(AuditEntry).where(AuditEntry.action == "entra_login_success")))
        .scalars()
        .all()
    )
    assert len(entries) == 1
    assert entries[0].actor == "alice@contoso.example"
    assert entries[0].details["auth_mode"] == "entra_oidc"


async def test_callback_does_not_provision_when_disabled(
    client: Any, monkeypatch: pytest.MonkeyPatch, signing_key: dict[str, Any]
) -> None:
    from app.core.settings import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "entra_oidc_client_id", CLIENT_ID, raising=False)
    monkeypatch.setattr(settings, "entra_oidc_client_secret", CLIENT_SECRET, raising=False)
    monkeypatch.setattr(settings, "entra_oidc_tenant_id", TENANT, raising=False)
    monkeypatch.setattr(settings, "entra_oidc_authority", AUTHORITY, raising=False)
    monkeypatch.setattr(settings, "entra_oidc_auto_provision", False, raising=False)
    oidc.TRANSPORT_OVERRIDE = mock_idp(signing_key)
    login = await client.get("/api/auth/entra/login", follow_redirects=False)
    attempt = oidc.decode_attempt_cookie(login.cookies["sia_entra_state"])
    assert attempt is not None
    oidc.TRANSPORT_OVERRIDE = mock_idp(
        signing_key, id_token=issue_id_token(signing_key, nonce=attempt.nonce)
    )
    response = await client.get(
        f"/api/auth/entra/callback?code=good-code&state={attempt.state}", follow_redirects=False
    )
    assert "code=unknown_user" in response.headers["location"]
    assert "sia_session" not in response.cookies


async def test_callback_names_an_identity_synced_without_a_display_name(
    sso_client: Any, signing_key: dict[str, Any], db: Any
) -> None:
    """A directory sync creates the identity with only a username; SSO must not drop the name.

    The ID token is the one place that carries the person's name for an SSO user, so a login
    fills the empty ``display_name`` / first / last name on the existing identity (the top bar
    and the reviewer lists show ``display_name`` and fall back to the login otherwise).
    """
    from sqlalchemy import select

    from app.models.identity import Identity

    synced = Identity(
        username="alice@contoso.example",
        email="alice@contoso.example",
        lifecycle_state="active",
        is_active=True,
    )
    db.add(synced)
    await db.commit()
    login = await sso_client.get("/api/auth/entra/login", follow_redirects=False)
    attempt = oidc.decode_attempt_cookie(login.cookies["sia_entra_state"])
    assert attempt is not None
    oidc.TRANSPORT_OVERRIDE = mock_idp(
        signing_key, id_token=issue_id_token(signing_key, nonce=attempt.nonce)
    )
    response = await sso_client.get(
        f"/api/auth/entra/callback?code=good-code&state={attempt.state}", follow_redirects=False
    )
    assert response.status_code == 302
    # The app commits through its own session; this one still holds the pre-SSO instance, so
    # expire it before re-reading or the identity map would hand back the stale columns.
    db.expire_all()
    identity = await db.scalar(select(Identity).where(Identity.username == "alice@contoso.example"))
    assert identity is not None
    assert identity.display_name == "Alice Doe"
    assert identity.first_name == "Alice"
    assert identity.last_name == "Doe"
    assert (await db.scalar(select(Identity))).id == identity.id  # no second identity


async def test_callback_keeps_a_display_name_the_identity_already_has(
    sso_client: Any, signing_key: dict[str, Any], db: Any
) -> None:
    """A name already on the identity (an HR profile, an admin edit) is never overwritten."""
    from sqlalchemy import select

    from app.models.identity import Identity

    db.add(
        Identity(
            username="alice@contoso.example",
            email="alice@contoso.example",
            display_name="Alice R. Doe",
            lifecycle_state="active",
            is_active=True,
        )
    )
    await db.commit()
    login = await sso_client.get("/api/auth/entra/login", follow_redirects=False)
    attempt = oidc.decode_attempt_cookie(login.cookies["sia_entra_state"])
    assert attempt is not None
    oidc.TRANSPORT_OVERRIDE = mock_idp(
        signing_key, id_token=issue_id_token(signing_key, nonce=attempt.nonce)
    )
    await sso_client.get(
        f"/api/auth/entra/callback?code=good-code&state={attempt.state}", follow_redirects=False
    )
    db.expire_all()
    identity = await db.scalar(select(Identity).where(Identity.username == "alice@contoso.example"))
    assert identity is not None
    assert identity.display_name == "Alice R. Doe"


async def test_callback_leaves_an_identity_the_user_does_not_link_alone(
    sso_client: Any, signing_key: dict[str, Any], db: Any
) -> None:
    """The lookup can find an identity the user row does not link; it is not renamed."""
    from sqlalchemy import select

    from app.models.identity import Identity
    from app.models.user import User

    # The user row links "Alice R. Doe" (username alice.anderson); the token's UPN is the other
    # identity's username, so the username lookup finds an identity this user does not link.
    linked = Identity(
        username="alice.anderson",
        email="alice.r@contoso.example",
        display_name="Alice R. Doe",
        lifecycle_state="active",
        is_active=True,
    )
    db.add(linked)
    await db.flush()
    db.add(
        Identity(
            username="alice@contoso.example",
            email="alice@contoso.example",
            lifecycle_state="active",
            is_active=True,
        )
    )
    db.add(
        User(
            username="alice@contoso.example",
            email="alice@contoso.example",
            password_hash="!",
            role="reviewer",
            is_active=True,
            identity_id=linked.id,
            must_change_password=False,
        )
    )
    await db.commit()
    login = await sso_client.get("/api/auth/entra/login", follow_redirects=False)
    attempt = oidc.decode_attempt_cookie(login.cookies["sia_entra_state"])
    assert attempt is not None
    oidc.TRANSPORT_OVERRIDE = mock_idp(
        signing_key, id_token=issue_id_token(signing_key, nonce=attempt.nonce)
    )
    await sso_client.get(
        f"/api/auth/entra/callback?code=good-code&state={attempt.state}", follow_redirects=False
    )
    db.expire_all()
    other = await db.scalar(select(Identity).where(Identity.username == "alice@contoso.example"))
    assert other is not None
    assert other.display_name is None  # found by username, but not this user's identity
    mine = await db.scalar(select(Identity).where(Identity.username == "alice.anderson"))
    assert mine is not None
    assert mine.display_name == "Alice R. Doe"


async def test_callback_leaves_the_name_empty_when_the_token_has_none(
    sso_client: Any, signing_key: dict[str, Any], db: Any
) -> None:
    """No name claim: the login is not stored as a display name; the directory can supply it."""
    from sqlalchemy import select

    from app.models.identity import Identity

    db.add(
        Identity(
            username="alice@contoso.example",
            email="alice@contoso.example",
            lifecycle_state="active",
            is_active=True,
        )
    )
    await db.commit()
    login = await sso_client.get("/api/auth/entra/login", follow_redirects=False)
    attempt = oidc.decode_attempt_cookie(login.cookies["sia_entra_state"])
    assert attempt is not None
    token = issue_id_token(
        signing_key,
        nonce=attempt.nonce,
        claims={"name": None, "given_name": None, "family_name": None},
    )
    oidc.TRANSPORT_OVERRIDE = mock_idp(signing_key, id_token=token)
    response = await sso_client.get(
        f"/api/auth/entra/callback?code=good-code&state={attempt.state}", follow_redirects=False
    )
    assert response.status_code == 302
    db.expire_all()
    identity = await db.scalar(select(Identity).where(Identity.username == "alice@contoso.example"))
    assert identity is not None
    assert identity.display_name is None
    assert identity.first_name is None
    assert identity.last_name is None
    me = (await sso_client.get("/api/auth/me")).json()
    assert me["username"] == "alice@contoso.example"


async def test_callback_clamps_a_token_name_to_the_column_length(
    sso_client: Any, signing_key: dict[str, Any], db: Any
) -> None:
    """A 255-column never receives a longer value (SQLite would take it; Postgres would not)."""
    from sqlalchemy import select

    from app.models.identity import Identity

    db.add(
        Identity(
            username="alice@contoso.example",
            email="alice@contoso.example",
            lifecycle_state="active",
            is_active=True,
        )
    )
    await db.commit()
    login = await sso_client.get("/api/auth/entra/login", follow_redirects=False)
    attempt = oidc.decode_attempt_cookie(login.cookies["sia_entra_state"])
    assert attempt is not None
    long_name = "A" * 300
    token = issue_id_token(
        signing_key,
        nonce=attempt.nonce,
        claims={"name": long_name, "given_name": long_name, "family_name": long_name},
    )
    oidc.TRANSPORT_OVERRIDE = mock_idp(signing_key, id_token=token)
    await sso_client.get(
        f"/api/auth/entra/callback?code=good-code&state={attempt.state}", follow_redirects=False
    )
    db.expire_all()
    identity = await db.scalar(select(Identity).where(Identity.username == "alice@contoso.example"))
    assert identity is not None
    assert identity.display_name == "A" * 255
    assert identity.first_name == "A" * 255
    assert identity.last_name == "A" * 255


def test_map_identity_does_not_use_the_login_as_a_display_name() -> None:
    mapped = oidc.map_identity({"preferred_username": "alice@contoso.example"})
    assert mapped["display_name"] is None
