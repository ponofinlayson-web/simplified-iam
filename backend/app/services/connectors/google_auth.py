"""Google Workspace service-account auth: JWT assertion (RS256) -> cached access token.

The key file is a write-only secret: it is parsed here, used to sign, and never returned.
"""

from __future__ import annotations

import json
import time
from typing import Any

import httpx
import jwt

from app.core.net import assert_outbound_url
from app.schemas.source import GOOGLE_SCOPES, GoogleWorkspaceConfig
from app.services.connectors import http_common

JWT_LIFETIME_SECONDS = 3600
UNREACHABLE = "Could not reach Google"
GRANT_TYPE = "urn:ietf:params:oauth:grant-type:jwt-bearer"

_text = http_common.text


class GoogleWorkspaceConnectorError(ValueError):
    """Raised when a Google Workspace auth, request or response is unusable (user-facing)."""


_TOKENS = http_common.TokenCache()


def clear_token_cache() -> None:
    """Drop cached access tokens (tests, or after a configuration change)."""
    _TOKENS.clear()


def parse_service_account(secret: str | None) -> dict[str, Any]:
    """Validate the service-account key file; the private key never leaves this module."""
    if not secret or not secret.strip():
        raise GoogleWorkspaceConnectorError("service_account_json is required")
    try:
        data = json.loads(secret)
    except json.JSONDecodeError as exc:
        raise GoogleWorkspaceConnectorError("service_account_json is not valid JSON") from exc
    if not isinstance(data, dict):
        raise GoogleWorkspaceConnectorError("service_account_json must be a JSON object")
    if not data.get("client_email") or not data.get("private_key"):
        raise GoogleWorkspaceConnectorError(
            "service_account_json must contain client_email and private_key"
        )
    if data.get("type") not in (None, "service_account"):
        raise GoogleWorkspaceConnectorError(
            "service_account_json is not a service-account key (type must be service_account)"
        )
    return data


def _sign_assertion(service_account: dict[str, Any], subject: str, token_url: str) -> str:
    now = int(time.time())
    claims = {
        "iss": service_account["client_email"],
        "scope": " ".join(GOOGLE_SCOPES),
        "aud": token_url,
        "exp": now + JWT_LIFETIME_SECONDS,
        "iat": now,
        "sub": subject,
    }
    try:
        return jwt.encode(claims, service_account["private_key"], algorithm="RS256")
    except (jwt.PyJWTError, ValueError, TypeError) as exc:
        raise GoogleWorkspaceConnectorError(
            f"Could not sign the service-account assertion ({exc.__class__.__name__})"
        ) from exc


async def fetch_token(
    config: GoogleWorkspaceConfig,
    secret: str | None,
    client: httpx.AsyncClient,
    *,
    force: bool = False,
) -> str:
    """A cached access token for ``(token_url, subject)``; re-signed when expired or forced."""
    service_account = parse_service_account(secret)
    key = (config.token_url, config.subject_email, service_account["client_email"])
    if not force:
        cached = _TOKENS.get(key)
        if cached:
            return cached
    assertion = _sign_assertion(service_account, config.subject_email, config.token_url)
    assert_outbound_url(config.token_url, field="token_url")
    try:
        response = await client.post(
            config.token_url,
            data={"grant_type": GRANT_TYPE, "assertion": assertion},
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
    except httpx.TimeoutException as exc:
        raise GoogleWorkspaceConnectorError("The Google token endpoint timed out") from exc
    except httpx.HTTPError as exc:
        raise GoogleWorkspaceConnectorError(f"{UNREACHABLE} ({exc.__class__.__name__})") from exc
    if response.status_code >= 400:
        detail = http_common.http_detail(response)
        hint = (
            " Check the service-account key and that domain-wide delegation is granted."
            if response.status_code in (400, 401, 403)
            else ""
        )
        raise GoogleWorkspaceConnectorError(
            f"Google authentication failed (HTTP {response.status_code})"
            + (f": {detail[:300]}" if detail else "")
            + hint
        )
    try:
        payload = response.json()
    except ValueError as exc:
        raise GoogleWorkspaceConnectorError("The Google token endpoint returned non-JSON") from exc
    token = _text((payload or {}).get("access_token"))
    if not token:
        raise GoogleWorkspaceConnectorError("The Google token endpoint returned no access_token")
    _TOKENS.put(key, token, int((payload or {}).get("expires_in") or 3600))
    return token


__all__ = [
    "GRANT_TYPE",
    "GoogleWorkspaceConnectorError",
    "JWT_LIFETIME_SECONDS",
    "UNREACHABLE",
    "clear_token_cache",
    "fetch_token",
    "parse_service_account",
]
