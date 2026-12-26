"""HTTP plumbing shared by the HTTP-based connectors (Web API, Entra, SCIM, Google Workspace).

Everything here was moved verbatim out of ``web_api.py`` / ``entra.py`` so the Phase O
connectors could reuse it without forking it; the original modules keep importing these
symbols under their historical names, so their behaviour (and tests) are unchanged.

Security notes
--------------
- The SSRF guard in :mod:`app.core.net` gates every URL a connector dials; nothing in this
  module resolves or dials around it.
- Secrets passed to :func:`redact` are stripped from any message that may reach a user.
- Every response is size-capped and every request carries a timeout.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin

import httpx

from app.core.settings import get_settings

TOKEN_EXPIRY_MARGIN_SECONDS = 60
REDIRECT_STATUSES = (301, 302, 303, 307, 308)
MAX_REDIRECTS = 5
MAX_RESPONSE_MB = 50
_BRACKET_INDEX = re.compile(r"\[(\d+)\]")


def redact(message: str, *secrets: str | None) -> str:
    """Remove secret material from a message that may reach a user or a log."""
    text = message
    for secret in secrets:
        if secret and len(secret) >= 4:
            text = text.replace(secret, "***")
    return text


def new_client(transport: httpx.AsyncBaseTransport | None) -> httpx.AsyncClient:
    """One HTTP client with the configured timeout; redirects are handled per connector."""
    return httpx.AsyncClient(
        transport=transport,
        timeout=httpx.Timeout(get_settings().http_timeout_seconds),
        follow_redirects=False,
        headers={"Accept": "application/json"},
    )


def check_response_size(response: httpx.Response, max_mb: int = MAX_RESPONSE_MB) -> None:
    """Refuse absurdly large bodies before they are parsed (memory-bomb guard).

    Raises ``ValueError``; callers translate it into their connector error type.
    """
    length = response.headers.get("content-length")
    if length and length.isdigit() and int(length) > max_mb * 1024 * 1024:
        raise ValueError(f"Response exceeded the {max_mb} MB limit")


def redirect_target(response: httpx.Response, current_url: str) -> str | None:
    """The absolute redirect target, or ``None`` when the response carries no ``Location``."""
    location = response.headers.get("location")
    if not location:
        return None
    return urljoin(current_url, location)


def next_link_url(response: httpx.Response, next_link: str) -> str:
    """Normalise a next link: absolute URLs win, relative ones resolve against the request."""
    if next_link.lower().startswith(("http://", "https://")):
        return next_link
    return urljoin(str(response.url), next_link)


def parse_json(response: httpx.Response, url: str) -> Any:
    """Decode a JSON body; a non-JSON body is a ``ValueError`` naming the content type."""
    try:
        return response.json()
    except ValueError as exc:
        raise ValueError(
            f"returned a non-JSON response from {url} "
            f"(content-type {response.headers.get('content-type') or 'unknown'})"
        ) from exc


def http_detail(response: httpx.Response) -> str:
    """The human-readable detail in an error body (``detail``, ``message`` or ``error``)."""
    try:
        body = response.json()
    except ValueError:
        return ""
    if isinstance(body, dict):
        for key in ("detail", "message", "error_description", "error"):
            value = body.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
            if value is not None and not isinstance(value, (dict, list)):
                return str(value).strip()
    return ""


async def send(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    data: dict[str, Any] | None = None,
    auth: httpx.BasicAuth | None = None,
) -> httpx.Response:
    """One request whose transport failures become ``ValueError`` messages (never a stack trace)."""
    try:
        return await client.request(
            method, url, params=params, headers=headers, data=data, auth=auth
        )
    except httpx.TimeoutException as exc:
        raise ValueError("The request timed out") from exc
    except httpx.HTTPError as exc:
        raise ValueError(f"Could not reach the server ({exc.__class__.__name__})") from exc


# --------------------------------------------------------------------------------------
# Scalar normalisation and JSONPath-lite extraction (from web_api.py, unchanged)
# --------------------------------------------------------------------------------------


def text(value: Any) -> str | None:
    """Normalise a scalar to a stripped string (numbers and booleans included)."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return None
    result = str(value).strip()
    return result or None


def truthy(value: Any) -> bool | None:
    """Interpret an ``is_active`` value: boolean, 0/1 or the usual strings."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    result = str(value).strip().lower()
    if result in ("true", "1", "yes", "y", "active", "enabled", "1.0"):
        return True
    if result in ("false", "0", "no", "n", "inactive", "disabled", "0.0", ""):
        return False
    return None


def split_names(value: Any, separator: str) -> list[str]:
    """Accept a list, a delimited string or a single value and return clean unique names."""
    if value is None:
        return []
    raw: list[Any]
    if isinstance(value, list):
        raw = value
    else:
        result = text(value)
        if result is None:
            return []
        raw = result.split(separator) if separator and separator in result else [result]
    names: list[str] = []
    for item in raw:
        result = text(item)
        if result and result not in names:
            names.append(result)
    return names


def split_path(path: str) -> list[str | int]:
    """Turn ``$.data.items[0].user`` into ``['data', 'items', 0, 'user']``."""
    cleaned = path.strip()
    if cleaned.startswith("$"):
        cleaned = cleaned[1:]
    if not cleaned:
        return []
    parts: list[str | int] = []
    for segment in cleaned.split("."):
        segment = segment.strip()
        if not segment:
            continue
        match = re.fullmatch(r"([^\[\]]*)((?:\[\d+\])*)", segment)
        if not match:  # pragma: no cover - defensive, the regex matches any segment
            parts.append(segment)
            continue
        name, brackets = match.group(1), match.group(2)
        if name:
            # A purely numeric segment is a list index (`result.0.users`).
            parts.append(int(name) if name.isdigit() else name)
        for index in _BRACKET_INDEX.findall(brackets):
            parts.append(int(index))
    return parts


def lookup_path(record: dict[str, Any], path: str) -> Any:
    """Resolve a field-map path against one record; ``None`` when absent or empty."""
    parts = split_path(path)
    if not parts:
        return None
    current: Any = record
    for part in parts:
        if isinstance(part, int):
            if not isinstance(current, list) or part >= len(current):
                return None
            current = current[part]
        else:
            if not isinstance(current, dict) or part not in current:
                return None
            current = current[part]
    return current


def resolve_path(payload: Any, path: str, *, missing: Any = None) -> Any:
    """Resolve a JSONPath-lite ``path`` against ``payload``; ``missing`` when it does not exist."""
    parts = split_path(path)
    if not parts:
        return payload
    current: Any = payload
    for part in parts:
        if isinstance(part, int):
            if not isinstance(current, list) or part >= len(current):
                return missing
            current = current[part]
        else:
            if not isinstance(current, dict) or part not in current:
                return missing
            current = current[part]
    return current


# --------------------------------------------------------------------------------------
# Token caching (shared by SCIM and Google; Web API and Entra keep their own dictionaries)
# --------------------------------------------------------------------------------------


@dataclass
class CachedToken:
    access_token: str
    expires_at: float


class TokenCache:
    """Process-local access-token cache: ``(key) → token`` with a monotonic expiry."""

    def __init__(self) -> None:
        self._tokens: dict[tuple[str, ...], CachedToken] = {}

    def get(self, key: tuple[str, ...]) -> str | None:
        cached = self._tokens.get(key)
        if cached is None or cached.expires_at <= time.monotonic():
            return None
        return cached.access_token

    def put(self, key: tuple[str, ...], access_token: str, expires_in: int) -> None:
        self._tokens[key] = CachedToken(
            access_token=access_token,
            expires_at=time.monotonic() + max(0, expires_in - TOKEN_EXPIRY_MARGIN_SECONDS),
        )

    def clear(self) -> None:
        self._tokens.clear()


__all__ = [
    "MAX_REDIRECTS",
    "MAX_RESPONSE_MB",
    "REDIRECT_STATUSES",
    "TOKEN_EXPIRY_MARGIN_SECONDS",
    "CachedToken",
    "TokenCache",
    "check_response_size",
    "http_detail",
    "lookup_path",
    "new_client",
    "next_link_url",
    "parse_json",
    "redact",
    "redirect_target",
    "resolve_path",
    "send",
    "split_names",
    "split_path",
    "text",
    "truthy",
]
