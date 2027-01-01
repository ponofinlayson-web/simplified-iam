"""Microsoft Entra ID single sign-on (OpenID Connect, authorization-code + PKCE).

Security model
--------------
- **PKCE is mandatory**: a 32-byte URL-safe verifier is generated per login attempt, only its
  S256 challenge is sent to the identity provider, and the verifier travels only on the
  back-channel token request.
- **state** is a 32-byte random value stored in a signed, short-lived, **httpOnly** browser
  cookie and compared in constant time; a failed comparison aborts the flow before the code is
  exchanged. state and nonce are single-use (a replay is rejected).
- **ID-token validation** is strict: signature via the tenant JWKS (RS256 only), ``iss``,
  ``aud``, ``exp``/``nbf`` with ±2 min clock skew, and the ``nonce`` bound to this login.
- Nothing secret is logged: the client secret, access token and ID token never reach the log,
  and errors carry an ``error_code`` rather than token material.

The token exchange and discovery documents are fetched with ``httpx``; tests inject a
``MockTransport`` through :data:`TRANSPORT_OVERRIDE`.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import secrets
import time
from dataclasses import dataclass, field
from typing import Any

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicNumbers

from app.core.net import assert_outbound_url
from app.core.settings import get_settings

logger = logging.getLogger("simplified-iam.entra_oidc")

DEFAULT_AUTHORITY_TEMPLATE = "https://login.microsoftonline.com/{tenant}/v2.0"
STATE_COOKIE = "sia_entra_state"
NONCE_COOKIE = "sia_entra_nonce"
PKCE_COOKIE = "sia_entra_pkce"
STATE_TTL_SECONDS = 600
CLOCK_SKEW_SECONDS = 120
ALLOWED_ALGS = ("RS256",)
# Replaced by tests with an httpx.MockTransport (never set in production).
TRANSPORT_OVERRIDE: httpx.AsyncBaseTransport | None = None
# Single-use state/nonce store, keyed by state. Process-local: the app is single-process by
# design (see decisions.md on lockout state).
_USED_STATES: set[str] = set()
_JWKS_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_DISCOVERY_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_JWKS_TTL_SECONDS = 3600


class OIDCError(RuntimeError):
    """Raised when the SSO flow cannot be completed; ``code`` is safe to show the user."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def reset() -> None:
    """Clear the single-use state and the discovery/JWKS caches (tests, config change)."""
    _USED_STATES.clear()
    _JWKS_CACHE.clear()
    _DISCOVERY_CACHE.clear()


def generate_code_verifier() -> str:
    """PKCE code verifier (RFC 7636: 43-128 chars of unreserved characters)."""
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=")


def code_challenge(verifier: str) -> str:
    """S256 PKCE challenge."""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def _random_token() -> str:
    return secrets.token_urlsafe(32)


def _b64url_decode(segment: str) -> bytes:
    padding_needed = -len(segment) % 4
    return base64.urlsafe_b64decode(segment + "=" * padding_needed)


def constant_time_equals(left: str, right: str) -> bool:
    """Constant-time string comparison (length differences still fail)."""
    return hmac.compare_digest(left.encode(), right.encode())


def decode_attempt_cookie(value: str | None) -> LoginAttempt | None:
    """Public alias for the cookie parser (used by the callback endpoint)."""
    return _cookie_decode(value)


def encode_attempt_cookie(attempt: LoginAttempt) -> str:
    """Public alias for the cookie encoder (used by the login endpoint)."""
    return _cookie_encode(attempt)


@dataclass
class LoginAttempt:
    """Everything bound to one login attempt (the cookie value is signed with the app secret)."""

    state: str
    nonce: str
    verifier: str
    created_at: float = field(default_factory=time.monotonic)


def _cookie_encode(attempt: LoginAttempt) -> str:
    """Serialize a login attempt as a signed cookie value (timestamp included for expiry)."""
    stamp = str(int(time.time()))
    payload = f"{attempt.state}.{attempt.nonce}.{attempt.verifier}.{stamp}"
    signature = hmac.new(
        get_settings().secret_key.encode(), payload.encode(), hashlib.sha256
    ).hexdigest()
    return f"{payload}.{signature}"


def _cookie_decode(value: str | None) -> LoginAttempt | None:
    """Parse the state cookie; ``None`` when malformed, unsigned or expired."""
    if not value:
        return None
    parts = value.split(".")
    if len(parts) != 5:
        return None
    state, nonce, verifier, stamp, signature = parts
    payload = f"{state}.{nonce}.{verifier}.{stamp}"
    expected = hmac.new(
        get_settings().secret_key.encode(), payload.encode(), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(signature, expected):
        return None
    try:
        created_at = int(stamp)
    except ValueError:
        return None
    if abs(time.time() - created_at) > STATE_TTL_SECONDS:
        return None
    if not state or not nonce or not verifier:
        return None
    return LoginAttempt(state=state, nonce=nonce, verifier=verifier, created_at=float(created_at))


def _tenant_base(authority: str) -> str:
    """Tenant base for the ``/oauth2/v2.0/...`` endpoints (authority without its ``/v2.0``)."""
    return authority.removesuffix("/v2.0")


def build_authorize_url(
    attempt: LoginAttempt,
    *,
    client_id: str,
    authority: str,
    redirect_uri: str,
    scope: str,
    prompt: str = "select_account",
    login_hint: str | None = None,
) -> str:
    """Build the authorization-endpoint redirect URL.

    The ``state`` parameter is the raw random value; the browser cookie carries the signed
    copy, so the callback can verify the provider echoed back what this attempt started with.
    """
    query = {
        "client_id": client_id,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "response_mode": "query",
        "scope": scope,
        "state": attempt.state,
        "nonce": attempt.nonce,
        "code_challenge": code_challenge(attempt.verifier),
        "code_challenge_method": "S256",
        "prompt": prompt,
    }
    if login_hint:
        query["login_hint"] = login_hint
    authorize_endpoint = f"{_tenant_base(authority)}/oauth2/v2.0/authorize"
    return str(httpx.Request("GET", authorize_endpoint, params=query).url)


def _client() -> httpx.AsyncClient:
    settings = get_settings()
    return httpx.AsyncClient(
        transport=TRANSPORT_OVERRIDE,
        timeout=httpx.Timeout(settings.http_timeout_seconds),
        follow_redirects=False,
    )


async def exchange_code(
    code: str,
    *,
    client_id: str,
    client_secret: str,
    redirect_uri: str,
    code_verifier: str,
    authority: str,
) -> dict[str, Any]:
    """Exchange the authorization code for tokens (PKCE verifier is always sent)."""
    if not code_verifier:
        raise OIDCError("invalid_request", "Missing PKCE verifier")
    token_url = f"{_tenant_base(authority)}/oauth2/v2.0/token"
    assert_outbound_url(token_url, field="authority")
    async with _client() as client:
        response = await client.post(
            token_url,
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "code": code,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
                "code_verifier": code_verifier,
                "scope": "openid profile email",
            },
            headers={"Accept": "application/json"},
        )
    if response.status_code >= 400:
        logger.info("Entra token exchange failed (HTTP %s)", response.status_code)
        raise OIDCError(
            "token_exchange_failed",
            "The identity provider rejected the sign-in code. Please try again.",
        )
    try:
        payload = response.json()
    except ValueError as exc:
        raise OIDCError(
            "token_exchange_failed", "Invalid token response from the identity provider"
        ) from exc
    if not isinstance(payload, dict) or not payload.get("id_token"):
        raise OIDCError("token_exchange_failed", "The identity provider returned no ID token")
    return payload


async def probe_token_endpoint(
    *,
    authority: str,
    client_id: str,
    client_secret: str,
    redirect_uri: str,
) -> dict[str, Any]:
    """Probe the token endpoint with an intentionally-invalid authorization code.

    Entra authenticates the client before it inspects the code, so the error it returns
    distinguishes the two failure classes: ``invalid_grant`` means the client id / secret were
    accepted (the probe code was bogus, as expected), while ``invalid_client`` (or
    ``unauthorized_client``) means the credentials were rejected.

    Returns ``{"ok": bool, "error": str | None, "detail": str}``.
    """
    token_url = f"{_tenant_base(authority)}/oauth2/v2.0/token"
    assert_outbound_url(token_url, field="authority")
    async with _client() as client:
        response = await client.post(
            token_url,
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "code": "sia-probe-invalid-code",
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
            headers={"Accept": "application/json"},
        )
    error = None
    try:
        payload = response.json()
        if isinstance(payload, dict):
            error = payload.get("error")
    except ValueError:
        payload = {}
    if error in ("invalid_client", "unauthorized_client"):
        return {
            "ok": False,
            "error": error,
            "detail": "The client ID or client secret was rejected.",
        }
    if error == "invalid_grant":
        return {
            "ok": True,
            "error": error,
            "detail": "Client credentials accepted (the probe code was rejected as expected).",
        }
    detail = f"The token endpoint answered HTTP {response.status_code}"
    if error:
        detail += f" ({error})"
    return {"ok": False, "error": error, "detail": detail}


async def discover(authority: str) -> dict[str, Any]:
    """Fetch the OpenID discovery document (cached with the JWKS it points at)."""
    assert_outbound_url(f"{authority}/.well-known/openid-configuration", field="authority")
    cache_key = f"discovery:{authority}"
    cached = _DISCOVERY_CACHE.get(cache_key)
    if cached and cached[0] > time.monotonic():
        return cached[1]
    async with _client() as client:
        response = await client.get(f"{authority}/.well-known/openid-configuration")
    if response.status_code >= 400:
        logger.info("Entra discovery failed (HTTP %s)", response.status_code)
        raise OIDCError("discovery_failed", "Could not read the identity provider configuration")
    try:
        payload = response.json()
    except ValueError as exc:
        raise OIDCError("discovery_failed", "Invalid discovery document") from exc
    if not isinstance(payload, dict) or not payload.get("jwks_uri"):
        raise OIDCError("discovery_failed", "Discovery document has no jwks_uri")
    _DISCOVERY_CACHE[cache_key] = (time.monotonic() + _JWKS_TTL_SECONDS, payload)
    return payload


async def fetch_jwks(jwks_uri: str) -> list[dict[str, Any]]:
    """Fetch and cache the JWKS for a tenant."""
    # The URI comes from the provider's discovery document, so it is attacker-influenced when
    # the authority is; it still must not point the server at an internal address.
    assert_outbound_url(jwks_uri, field="jwks_uri")
    cached = _JWKS_CACHE.get(f"jwks:{jwks_uri}")
    if cached and cached[0] > time.monotonic():
        return cached[1]
    async with _client() as client:
        response = await client.get(jwks_uri)
    if response.status_code >= 400:
        logger.info("Entra JWKS fetch failed (HTTP %s)", response.status_code)
        raise OIDCError("jwks_failed", "Could not read the identity provider signing keys")
    try:
        payload = response.json()
    except ValueError as exc:
        raise OIDCError("jwks_failed", "Invalid JWKS response") from exc
    keys = payload.get("keys") if isinstance(payload, dict) else None
    if not isinstance(keys, list) or not keys:
        raise OIDCError("jwks_failed", "The identity provider published no signing keys")
    _JWKS_CACHE[f"jwks:{jwks_uri}"] = (time.monotonic() + _JWKS_TTL_SECONDS, keys)
    return keys


def _rsa_public_key(jwk: dict[str, Any]):
    """Build an RSA public key object from a JWK (``n``/``e`` are base64url integers)."""
    numbers = RSAPublicNumbers(
        e=int.from_bytes(_b64url_decode(str(jwk["e"])), "big"),
        n=int.from_bytes(_b64url_decode(str(jwk["n"])), "big"),
    )
    return numbers.public_key()


def verify_id_token(
    id_token: str,
    *,
    authority: str,
    client_id: str,
    nonce: str,
    jwks: list[dict[str, Any]],
    clock_skew: int = CLOCK_SKEW_SECONDS,
) -> dict[str, Any]:
    """Validate an Entra ID token and return its claims.

    Checks, in order: parseable JWT → algorithm allowed → key found by ``kid`` → signature →
    ``iss`` → ``aud`` → ``exp``/``nbf`` (with clock skew) → ``nonce``.
    """
    try:
        header = jwt.get_unverified_header(id_token)
    except jwt.PyJWTError as exc:
        raise OIDCError("invalid_id_token", "The ID token could not be read") from exc
    algorithm = header.get("alg")
    if algorithm not in ALLOWED_ALGS:
        raise OIDCError("invalid_id_token", f"Unsupported ID-token algorithm '{algorithm}'")
    key_id = header.get("kid")
    jwk = next((item for item in jwks if item.get("kid") == key_id), None)
    if jwk is None:
        raise OIDCError("invalid_id_token", "The ID token was signed with an unknown key")
    try:
        public_key = _rsa_public_key(jwk)
    except (KeyError, ValueError) as exc:
        raise OIDCError("invalid_id_token", "The identity provider key is malformed") from exc
    try:
        claims = jwt.decode(
            id_token,
            key=public_key,
            algorithms=list(ALLOWED_ALGS),
            audience=client_id,
            issuer=authority,
            leeway=clock_skew,
            options={"require": ["exp", "iat", "iss", "aud", "sub"]},
        )
    except jwt.InvalidAudienceError as exc:
        raise OIDCError(
            "invalid_audience", "The ID token was issued for another application"
        ) from exc
    except jwt.InvalidIssuerError as exc:
        raise OIDCError(
            "invalid_issuer", "The ID token came from an unexpected identity provider"
        ) from exc
    except jwt.ExpiredSignatureError as exc:
        raise OIDCError("expired_token", "The ID token has expired") from exc
    except jwt.ImmatureSignatureError as exc:
        raise OIDCError("not_yet_valid", "The ID token is not valid yet") from exc
    except jwt.MissingRequiredClaimError as exc:
        raise OIDCError("invalid_id_token", "The ID token is missing required claims") from exc
    except jwt.PyJWTError as exc:
        raise OIDCError("invalid_signature", "The ID token signature is invalid") from exc
    token_nonce = claims.get("nonce")
    if not token_nonce or not constant_time_equals(str(token_nonce), nonce):
        raise OIDCError("invalid_nonce", "The ID token nonce does not match this sign-in attempt")
    if not claims.get("sub"):
        raise OIDCError("invalid_id_token", "The ID token has no subject")
    return claims


def map_identity(claims: dict[str, Any]) -> dict[str, str | None]:
    """Map Entra claims to a username/email/display name.

    ``preferred_username`` is the documented UPN claim for Entra v2 tokens; ``email`` and
    ``upn`` are accepted as fallbacks (the mock tenant and some tenants emit them).
    """
    username = (
        claims.get("preferred_username")
        or claims.get("email")
        or claims.get("upn")
        or claims.get("mail")
    )
    email = claims.get("email") or claims.get("preferred_username") or claims.get("upn")
    # No fallback to the username: an identity's display name is a name. Without one the top
    # bar shows the login itself, and the directory / HR sync can supply the name later.
    given_name = claims.get("given_name")
    family_name = claims.get("family_name")
    display_name = claims.get("name") or given_name or family_name
    return {
        "username": str(username).strip() if username else None,
        "email": str(email).strip() if email else None,
        "display_name": str(display_name).strip() if display_name else None,
        "first_name": str(given_name).strip() if given_name else None,
        "last_name": str(family_name).strip() if family_name else None,
    }


def resolve_identity(username: str, email: str | None) -> str:
    """Pick the identity key: username first, then email."""
    return (username or email or "").strip()


def is_used(state: str) -> bool:
    """True when the state has already been consumed."""
    return state in _USED_STATES


def mark_used(state: str) -> None:
    """Mark a state as consumed (single use)."""
    _USED_STATES.add(state)


__all__ = [
    "ALLOWED_ALGS",
    "CLOCK_SKEW_SECONDS",
    "DEFAULT_AUTHORITY_TEMPLATE",
    "LoginAttempt",
    "NONCE_COOKIE",
    "OIDCError",
    "PKCE_COOKIE",
    "STATE_COOKIE",
    "STATE_TTL_SECONDS",
    "TRANSPORT_OVERRIDE",
    "_DISCOVERY_CACHE",
    "_JWKS_CACHE",
    "_USED_STATES",
    "build_authorize_url",
    "code_challenge",
    "constant_time_equals",
    "decode_attempt_cookie",
    "discover",
    "encode_attempt_cookie",
    "exchange_code",
    "fetch_jwks",
    "generate_code_verifier",
    "is_used",
    "map_identity",
    "mark_used",
    "probe_token_endpoint",
    "reset",
    "verify_id_token",
]
