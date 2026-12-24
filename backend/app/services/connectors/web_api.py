"""Generic Web API connector: any JSON-over-HTTP endpoint as an identity source.

Flow
----
1. Authenticate per request: ``none``, ``basic``, ``bearer``, ``api_key`` or
   ``oauth2_client_credentials`` (a token is fetched once, cached until expiry and refreshed
   once when the API answers 401).
2. Fetch the accounts endpoint page by page — ``none``, ``limit_offset``, ``cursor`` or
   ``next_link`` — stopping on an empty/short page, an absent cursor or a next link that
   leaves the allowed hosts.
3. Extract records with a JSONPath-lite ``record_path`` (dotted path, numeric indices,
   optional ``$`` prefix and ``[n]`` brackets) and map each one through ``field_map``.
4. Turn an account field (list or separator-delimited string) into entitlement names, and
   optionally enrich them from a paged entitlement catalog endpoint.
5. Hand the mapped records to the existing snapshot-apply pipeline.

Security notes
--------------
- The SSRF guard in :mod:`app.core.net` gates the base URL, the token URL and **every**
  followed ``next_link``; this module never resolves or dials around it.
- Redirects are never followed blindly: a 3xx is returned to the caller as an error unless
  the ``Location`` target passes the same guard and the same host allow-list.
- Secrets (bearer token, API key, basic password, OAuth2 client secret) come from
  ``connector_secret`` and never appear in a config dump, log line or error message.
- Every response is capped (50 MB) and every request carries a timeout.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

from app.core.net import OutboundURLBlocked, assert_outbound_url
from app.core.settings import get_settings
from app.schemas.source import (
    WEB_API_MAX_RESPONSE_MB,
    WEB_API_PREVIEW_ROWS,
    WebApiConfig,
)
from app.services.connectors.delimited_file import MappedRecord

logger = logging.getLogger("simplified-iam.web_api")

TOKEN_EXPIRY_MARGIN_SECONDS = 60
REDIRECT_STATUSES = (301, 302, 303, 307, 308)
MAX_REDIRECTS = 5
_MAX_PAGES_HARD_CEILING = 10_000
_BRACKET_INDEX = re.compile(r"\[(\d+)\]")


class WebApiConnectorError(ValueError):
    """Raised when a Web API request, mapping or response is unusable (user-facing message)."""


@dataclass
class WebApiSnapshot:
    """Result of one full fetch."""

    accounts: list[MappedRecord] = field(default_factory=list)
    entitlements: list[dict[str, Any]] = field(default_factory=list)
    entries_skipped: int = 0
    pages: int = 0
    entitlement_pages: int = 0


@dataclass
class WebApiPreview:
    """Mapped sample records plus request telemetry (never persisted)."""

    ok: bool
    status_code: int
    latency_ms: int
    message: str
    sample_count: int
    total_seen: int
    skipped: int
    pages: int
    records: list[MappedRecord]
    skipped_reasons: list[str] = field(default_factory=list)


@dataclass
class _CachedToken:
    access_token: str
    expires_at: float


# (token_url, client_id, scope) → token. Process-local, never persisted, never logged.
_TOKEN_CACHE: dict[tuple[str, str, str], _CachedToken] = {}
# Tests (and only tests) inject a mock transport here; production always uses the network.
TRANSPORT_OVERRIDE: httpx.AsyncBaseTransport | None = None


def clear_token_cache() -> None:
    """Drop cached OAuth2 tokens (tests, or after a configuration change)."""
    _TOKEN_CACHE.clear()


def _redact(message: str, *secrets: str | None) -> str:
    """Remove secret material from a message that may reach a user or a log."""
    text = message
    for secret in secrets:
        if secret and len(secret) >= 4:
            text = text.replace(secret, "***")
    return text


# --------------------------------------------------------------------------------------
# JSONPath-lite extraction
# --------------------------------------------------------------------------------------


def _split_path(path: str) -> list[str | int]:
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


def extract_path(payload: Any, path: str) -> Any:
    """Resolve a JSONPath-lite ``path`` against ``payload``; raise when it does not exist.

    An empty ``path`` means "the whole payload". A path that walks past a ``null`` or a
    missing key is an error rather than a silent ``None``: a wrong ``record_path`` must fail
    loudly instead of aggregating zero accounts.
    """
    parts = _split_path(path)
    if not parts:
        return payload
    current = payload
    walked: list[str] = []
    for part in parts:
        if isinstance(part, int):
            if not isinstance(current, list):
                raise WebApiConnectorError(
                    f"Response path '{'.'.join(walked) or '$'}' is not an array "
                    f"(wanted index {part})"
                )
            if part >= len(current):
                raise WebApiConnectorError(
                    f"Response path '[{part}]' is out of range at '{'.'.join(walked) or '$'}'"
                )
            current = current[part]
            walked.append(f"[{part}]")
        else:
            if not isinstance(current, dict):
                raise WebApiConnectorError(
                    f"Response path '{'.'.join(walked) or '$'}' is not an object "
                    f"(wanted key '{part}')"
                )
            if part not in current:
                raise WebApiConnectorError(
                    f"Response path '{path}' not found: missing '{part}' at "
                    f"'{'.'.join(walked) or '$'}'"
                )
            current = current[part]
            walked.append(str(part))
    return current


def _lookup(record: dict[str, Any], path: str) -> Any:
    """Resolve a field-map path against one record; ``None`` when absent or empty."""
    parts = _split_path(path)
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


def _text(value: Any) -> str | None:
    """Normalise a scalar to a stripped string (numbers and booleans included)."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return None
    text = str(value).strip()
    return text or None


def _truthy(value: Any) -> bool | None:
    """Interpret an ``is_active`` value: boolean, 0/1 or the usual strings."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    text = str(value).strip().lower()
    if text in ("true", "1", "yes", "y", "active", "enabled", "1.0"):
        return True
    if text in ("false", "0", "no", "n", "inactive", "disabled", "0.0", ""):
        return False
    return None


def _split_names(value: Any, separator: str) -> list[str]:
    """Accept a list, a delimited string or a single value and return clean unique names."""
    if value is None:
        return []
    raw: list[Any]
    if isinstance(value, list):
        raw = value
    else:
        text = _text(value)
        if text is None:
            return []
        raw = text.split(separator) if separator and separator in text else [text]
    names: list[str] = []
    for item in raw:
        text = _text(item)
        if text and text not in names:
            names.append(text)
    return names


# --------------------------------------------------------------------------------------
# Mapping
# --------------------------------------------------------------------------------------


def map_record(
    record: dict[str, Any],
    config: WebApiConfig,
) -> tuple[MappedRecord | None, str | None]:
    """Map one raw record to a :class:`MappedRecord`.

    Returns ``(record, None)`` on success, or ``(None, reason)`` when the record has no
    ``native_id`` (the only required field) — the caller counts and reports it.
    """
    field_map = config.accounts.field_map
    native_id = _text(_lookup(record, field_map["native_id"]))
    if not native_id:
        return None, f"record has no native_id (path '{field_map['native_id']}')"

    def value(target: str) -> str | None:
        path = field_map.get(target)
        return _text(_lookup(record, path)) if path else None

    attributes: dict[str, Any] = {
        key: item for key, item in record.items() if not isinstance(item, (dict, list))
    }
    active = _truthy(_lookup(record, field_map["is_active"])) if "is_active" in field_map else None
    attributes["is_active"] = True if active is None else active
    if "first_name" in field_map or "last_name" in field_map:
        attributes["first_name"] = value("first_name")
        attributes["last_name"] = value("last_name")

    mapped = MappedRecord(
        native_id=native_id,
        account_name=value("account_name") or native_id,
        display_name=value("display_name") or value("account_name") or native_id,
        email=value("email"),
        manager=value("manager"),
        department=value("department"),
        title=value("title"),
        location=value("location"),
        first_name=value("first_name"),
        last_name=value("last_name"),
        attributes=attributes,
    )
    entitlement_config = config.entitlements
    if entitlement_config and entitlement_config.field:
        names = _split_names(
            _lookup(record, entitlement_config.field), entitlement_config.separator or "|"
        )
        mapped.entitlements.extend(names)
        for name in names:
            mapped.entitlement_types[name] = entitlement_config.type
    return mapped, None


# --------------------------------------------------------------------------------------
# HTTP plumbing
# --------------------------------------------------------------------------------------


def _client(transport: httpx.AsyncBaseTransport | None) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=transport or TRANSPORT_OVERRIDE,
        timeout=httpx.Timeout(get_settings().http_timeout_seconds),
        follow_redirects=False,
        headers={"Accept": "application/json"},
    )


def assert_base_url_allowed(config: WebApiConfig) -> None:
    """Refuse to send credentials to a private/non-HTTP base URL."""
    assert_outbound_url(config.base_url, field="base_url")


def assert_target_allowed(config: WebApiConfig, url: str, *, field: str = "url") -> None:
    """Guard one outbound URL *and* enforce the ``next_link`` host allow-list."""
    assert_outbound_url(url, field=field)
    host = (urlsplit(url).hostname or "").lower()
    if host not in config.resolved_allowed_hosts:
        raise WebApiConnectorError(
            f"{field} host '{host}' is not allowed; next links must stay on "
            f"{', '.join(sorted(config.resolved_allowed_hosts))} "
            "(add allowed_hosts to permit more)"
        )


def _endpoint_url(config: WebApiConfig, endpoint: str) -> str:
    """Join the base URL and an endpoint (absolute endpoints are kept as-is)."""
    if endpoint.lower().startswith(("http://", "https://")):
        return endpoint
    if not endpoint.startswith("/"):
        endpoint = "/" + endpoint
    return urljoin(config.base_url + "/", endpoint.lstrip("/"))


async def _check_response_size(response: httpx.Response) -> None:
    """Refuse absurdly large bodies before they are parsed (memory-bomb guard)."""
    length = response.headers.get("content-length")
    if length and length.isdigit() and int(length) > WEB_API_MAX_RESPONSE_MB * 1024 * 1024:
        raise WebApiConnectorError(f"Response exceeded the {WEB_API_MAX_RESPONSE_MB} MB limit")


def _redirect_target(response: httpx.Response, current_url: str) -> str | None:
    location = response.headers.get("location")
    if not location:
        return None
    return urljoin(current_url, location)


def _parse_json(response: httpx.Response, url: str) -> Any:
    try:
        return response.json()
    except ValueError as exc:
        raise WebApiConnectorError(
            f"The API returned a non-JSON response from {url} "
            f"(content-type {response.headers.get('content-type') or 'unknown'})"
        ) from exc


async def _request(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    config: WebApiConfig,
    *,
    secret: str | None,
    token: str | None = None,
    params: dict[str, Any] | None = None,
    json_body: Any = None,
    extra_headers: dict[str, str] | None = None,
    redirects: int = 0,
) -> tuple[httpx.Response, Any]:
    """One authenticated request with redirect policy, size cap and error mapping."""
    headers = dict(config.headers or {})
    if extra_headers:
        headers.update(extra_headers)
    auth_type = config.auth.type
    if auth_type == "basic":
        credentials = httpx.BasicAuth(config.auth.username or "", secret or "")
        # httpx builds the header itself; keep it out of ``headers`` so it is never logged.
        request_auth: httpx.BasicAuth | None = credentials
    else:
        request_auth = None
        if auth_type == "bearer":
            headers["Authorization"] = f"Bearer {secret or ''}"
        elif auth_type == "api_key":
            headers[config.auth.header_name or "X-API-Key"] = secret or ""
        elif auth_type == "oauth2_client_credentials" and token:
            headers["Authorization"] = f"Bearer {token}"

    try:
        response = await client.request(
            method,
            url,
            params=params,
            json=json_body if json_body is not None else None,
            headers=headers,
            auth=request_auth,
        )
    except httpx.TimeoutException as exc:
        raise WebApiConnectorError(f"The API timed out after {config.timeout_seconds:g}s") from exc
    except httpx.HTTPError as exc:
        raise WebApiConnectorError(f"Could not reach the API ({exc.__class__.__name__})") from exc

    if response.status_code in REDIRECT_STATUSES:
        if redirects >= MAX_REDIRECTS:
            raise WebApiConnectorError(
                f"The API redirected more than {MAX_REDIRECTS} times (redirect loop?)"
            )
        target = _redirect_target(response, url)
        if not target:
            raise WebApiConnectorError(
                f"The API answered {response.status_code} without a Location header"
            )
        try:
            assert_target_allowed(config, target, field="redirect target")
        except OutboundURLBlocked as exc:
            raise WebApiConnectorError(str(exc)) from exc
        # Cross-host redirects are refused by assert_target_allowed unless the target host is
        # explicitly allowed; the guard runs again on the resolved address.
        return await _request(
            client,
            method,
            target,
            config,
            secret=secret,
            token=token,
            params=params,
            json_body=json_body,
            extra_headers=extra_headers,
            redirects=redirects + 1,
        )

    await _check_response_size(response)
    if response.status_code >= 400:
        raise await _http_error(response, url, secret)
    return response, _parse_json(response, url)


async def _http_error(
    response: httpx.Response, url: str, secret: str | None
) -> WebApiConnectorError:
    """Translate an HTTP error status into a clear, non-leaking message."""
    status_code = response.status_code
    detail = ""
    try:
        body = response.json()
        if isinstance(body, dict):
            detail = str(body.get("message") or body.get("error") or "").strip()
    except ValueError:
        detail = ""
    detail = _redact(detail, secret)[:300]
    suffix = f": {detail}" if detail else ""
    if status_code in (401, 403):
        return WebApiConnectorError(
            f"Authentication failed (HTTP {status_code}) from {url}{suffix}"
        )
    if status_code == 404:
        return WebApiConnectorError(f"Endpoint not found (HTTP 404) at {url}{suffix}")
    if status_code == 429:
        return WebApiConnectorError(f"The API is throttling requests (HTTP 429){suffix}")
    return WebApiConnectorError(f"The API request failed (HTTP {status_code}) from {url}{suffix}")


# --------------------------------------------------------------------------------------
# OAuth2 client credentials
# --------------------------------------------------------------------------------------


async def fetch_token(
    config: WebApiConfig,
    secret: str | None,
    client: httpx.AsyncClient,
    *,
    force: bool = False,
) -> str:
    """Return a cached access token or request one with the client-credentials grant."""
    auth = config.auth
    if not (secret or "").strip():
        raise WebApiConnectorError("OAuth2 client secret is required")
    key = (auth.token_url or "", auth.client_id or "", auth.scope or "")
    cached = _TOKEN_CACHE.get(key)
    if cached is not None and not force and cached.expires_at > time.monotonic():
        return cached.access_token
    assert_outbound_url(auth.token_url or "", field="auth.token_url")
    form: dict[str, str] = {
        "grant_type": "client_credentials",
        "client_id": auth.client_id or "",
        "client_secret": secret or "",
    }
    if auth.scope:
        form["scope"] = auth.scope
    if auth.audience:
        form["audience"] = auth.audience
    try:
        response = await client.post(
            auth.token_url or "",
            data=form,
            headers={
                "Accept": "application/json",
                "Content-Type": "application/x-www-form-urlencoded",
            },
        )
    except httpx.TimeoutException as exc:
        raise WebApiConnectorError("The OAuth2 token endpoint timed out") from exc
    except httpx.HTTPError as exc:
        raise WebApiConnectorError(
            f"Could not reach the OAuth2 token endpoint ({exc.__class__.__name__})"
        ) from exc
    if response.status_code >= 400:
        raise WebApiConnectorError(
            f"Authentication failed: the OAuth2 token endpoint answered "
            f"HTTP {response.status_code} (check client id, secret and scope)"
        )
    try:
        payload = response.json()
    except ValueError as exc:
        raise WebApiConnectorError(
            "The OAuth2 token endpoint returned a non-JSON response"
        ) from exc
    token = str((payload or {}).get("access_token") or "")
    if not token:
        raise WebApiConnectorError("The OAuth2 token response did not include an access_token")
    try:
        expires_in = int((payload or {}).get("expires_in") or 3600)
    except (TypeError, ValueError):
        expires_in = 3600
    _TOKEN_CACHE[key] = _CachedToken(
        access_token=token,
        expires_at=time.monotonic() + max(0, expires_in - TOKEN_EXPIRY_MARGIN_SECONDS),
    )
    return token


# --------------------------------------------------------------------------------------
# Paging
# --------------------------------------------------------------------------------------


@dataclass
class _PageContext:
    """Mutable paging state shared by the page loop and its helpers."""

    pages: int = 0
    params: dict[str, Any] = field(default_factory=dict)
    url: str = ""
    seen_urls: set[str] = field(default_factory=set)


def _page_params(config: WebApiConfig, index: int) -> dict[str, Any]:
    pagination = config.pagination
    if pagination.type != "limit_offset":
        return {}
    return {
        pagination.limit_param or "limit": pagination.page_size,
        pagination.offset_param or "offset": pagination.offset_value(index),
    }


async def _authorized_request(
    client: httpx.AsyncClient,
    config: WebApiConfig,
    secret: str | None,
    method: str,
    url: str,
    *,
    params: dict[str, Any] | None,
    json_body: Any = None,
    token: str | None = None,
) -> tuple[httpx.Response, Any, str | None]:
    """Issue a request, refreshing an OAuth2 token exactly once when the API rejects it."""
    auth_type = config.auth.type
    used_token = token
    if auth_type == "oauth2_client_credentials" and used_token is None:
        used_token = await fetch_token(config, secret, client)
    try:
        response, payload = await _request(
            client,
            method,
            url,
            config,
            secret=secret,
            token=used_token,
            params=params,
            json_body=json_body,
        )
    except WebApiConnectorError as exc:
        if auth_type != "oauth2_client_credentials" or "401" not in str(exc):
            raise
        used_token = await fetch_token(config, secret, client, force=True)
        response, payload = await _request(
            client,
            method,
            url,
            config,
            secret=secret,
            token=used_token,
            params=params,
            json_body=json_body,
        )
    return response, payload, used_token


async def _fetch_pages(
    client: httpx.AsyncClient,
    config: WebApiConfig,
    secret: str | None,
    *,
    endpoint: str,
    method: str = "GET",
    json_body: Any = None,
    record_path: str = "",
    max_pages: int | None = None,
    token: str | None = None,
) -> tuple[list[Any], int, str | None, int]:
    """Fetch every page of a collection and return ``(records, pages, token, status)``."""
    limit = min(max_pages or config.max_pages, _MAX_PAGES_HARD_CEILING)
    pagination = config.pagination
    context = _PageContext(url=_endpoint_url(config, endpoint))
    collected: list[Any] = []
    status_code = 0
    while context.pages < limit:
        params = dict(context.params)
        if pagination.type == "limit_offset":
            params.update(_page_params(config, context.pages))
        response, payload, token = await _authorized_request(
            client,
            config,
            secret,
            method,
            context.url,
            params=params or None,
            json_body=json_body if method == "POST" else None,
            token=token,
        )
        context.pages += 1
        status_code = response.status_code
        page_records = _records_from_page(payload, record_path, context.url)
        collected.extend(page_records)
        if pagination.type == "none":
            break
        if pagination.type == "limit_offset":
            if len(page_records) < pagination.page_size or not page_records:
                break
            continue
        if pagination.type == "cursor":
            cursor = _lookup(payload, pagination.cursor_path or "")
            if cursor in (None, ""):
                break
            context.params = {pagination.cursor_param or "cursor": cursor}
            continue
        # next_link
        next_link = _lookup(payload, pagination.next_link_path or "")
        if next_link in (None, ""):
            break
        next_url = _next_link_url(response, str(next_link))
        if next_url in context.seen_urls:
            raise WebApiConnectorError(
                "Pagination does not terminate: the API repeated the same next link"
            )
        context.seen_urls.add(next_url)
        assert_target_allowed(config, next_url, field="next_link")
        context.url = next_url
    return collected, context.pages, token, status_code


def _records_from_page(payload: Any, record_path: str, url: str) -> list[dict[str, Any]]:
    """Extract the record list from one page, rejecting non-array shapes."""
    try:
        records = extract_path(payload, record_path)
    except WebApiConnectorError as exc:
        raise WebApiConnectorError(f"{exc} (accounts endpoint {url})") from exc
    if records is None:
        return []
    if not isinstance(records, list):
        raise WebApiConnectorError(
            f"record_path '{record_path or '$'}' did not resolve to an array "
            f"(got {type(records).__name__})"
        )
    return [item for item in records if isinstance(item, dict)]


def _next_link_url(response: httpx.Response, next_link: str) -> str:
    """Normalise a next link: absolute URLs win, relative ones resolve against the request."""
    if next_link.lower().startswith(("http://", "https://")):
        return next_link
    return urljoin(str(response.url), next_link)


# --------------------------------------------------------------------------------------
# Public API: validate / preview / fetch
# --------------------------------------------------------------------------------------


async def _prepare(
    config: WebApiConfig,
    secret: str | None,
    client: httpx.AsyncClient,
) -> str | None:
    """Validate the outbound targets and pre-flight an OAuth2 token (fail fast)."""
    assert_base_url_allowed(config)
    if config.auth.type == "oauth2_client_credentials":
        return await fetch_token(config, secret, client, force=True)
    return None


async def validate(
    config: dict[str, Any] | WebApiConfig,
    secret: str | None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """One authenticated page-1 request to prove the config works before it is saved."""
    parsed = config if isinstance(config, WebApiConfig) else WebApiConfig.model_validate(config)
    started = time.monotonic()
    try:
        async with _client(transport) as client:
            token = await _prepare(parsed, secret, client)
            records, pages, _, status_code = await _fetch_pages(
                client,
                parsed,
                secret,
                endpoint=parsed.accounts.endpoint,
                method=parsed.accounts.method,
                json_body=parsed.accounts.request_body or None,
                record_path=parsed.accounts.record_path,
                max_pages=1,
                token=token,
            )
    except WebApiConnectorError:
        raise
    except OutboundURLBlocked:
        raise
    except httpx.HTTPError as exc:
        raise WebApiConnectorError(f"Could not reach the API ({exc.__class__.__name__})") from exc
    latency_ms = int((time.monotonic() - started) * 1000)
    mapped, skipped = _map_all(records, parsed)
    message = (
        f"Connected (HTTP {status_code}): {len(records)} record(s) on page 1, "
        f"{len(mapped)} mapped" + (f", {skipped} skipped" if skipped else "")
    )
    return {
        "ok": True,
        "message": message,
        "sample_count": len(mapped),
        "records_seen": len(records),
        "skipped": skipped,
        "pages": pages,
        "latency_ms": latency_ms,
        "status_code": status_code,
        "auth_type": parsed.auth.type,
        "base_url": parsed.base_url,
        "warnings": [],
    }


async def preview(
    config: dict[str, Any] | WebApiConfig,
    secret: str | None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> WebApiPreview:
    """Return the first mapped records so the admin can verify the field map pre-save."""
    parsed = config if isinstance(config, WebApiConfig) else WebApiConfig.model_validate(config)
    started = time.monotonic()
    try:
        async with _client(transport) as client:
            token = await _prepare(parsed, secret, client)
            records, pages, _, status_code = await _fetch_pages(
                client,
                parsed,
                secret,
                endpoint=parsed.accounts.endpoint,
                method=parsed.accounts.method,
                json_body=parsed.accounts.request_body or None,
                record_path=parsed.accounts.record_path,
                max_pages=1,
                token=token,
            )
    except (WebApiConnectorError, OutboundURLBlocked) as exc:
        return _failed_preview(str(exc), started)
    latency_ms = int((time.monotonic() - started) * 1000)
    mapped, skipped, reasons = _map_all_with_reasons(records, parsed)
    sample = mapped[:WEB_API_PREVIEW_ROWS]
    message = (
        f"HTTP {status_code} · {len(records)} record(s) on page 1 · "
        f"{len(sample)} mapped sample row(s)" + (f" · {skipped} skipped" if skipped else "")
    )
    return WebApiPreview(
        ok=True,
        status_code=status_code,
        latency_ms=latency_ms,
        message=message,
        sample_count=len(sample),
        total_seen=len(records),
        skipped=skipped,
        pages=pages,
        records=sample,
        skipped_reasons=reasons,
    )


def _failed_preview(message: str, started: float) -> WebApiPreview:
    """Build a failed preview payload (never includes the secret or a stack trace)."""
    return WebApiPreview(
        ok=False,
        status_code=0,
        latency_ms=int((time.monotonic() - started) * 1000),
        message=message,
        sample_count=0,
        total_seen=0,
        skipped=0,
        pages=0,
        records=[],
    )


def _map_all(raw_records: list[Any], config: WebApiConfig) -> tuple[list[MappedRecord], int]:
    """Map a page of raw records, returning the mapped list and the skipped count."""
    mapped: list[MappedRecord] = []
    skipped = 0
    for record in raw_records:
        item, _ = map_record(record, config)
        if item is None:
            skipped += 1
        else:
            mapped.append(item)
    return mapped, skipped


def _map_all_with_reasons(
    raw_records: list[Any], config: WebApiConfig
) -> tuple[list[MappedRecord], int, list[str]]:
    mapped, skipped = _map_all(raw_records, config)
    reasons: list[str] = []
    for index, record in enumerate(raw_records):
        item, reason = map_record(record, config)
        if item is None and reason:
            reasons.append(f"row {index}: {reason}")
    return mapped, skipped, reasons


async def fetch(
    config: dict[str, Any] | WebApiConfig,
    secret: str | None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> WebApiSnapshot:
    """Fetch every account (and the entitlement catalog when configured)."""
    parsed = config if isinstance(config, WebApiConfig) else WebApiConfig.model_validate(config)
    snapshot = WebApiSnapshot()
    try:
        async with _client(transport) as client:
            token = await _prepare(parsed, secret, client)
            records, pages, token, _ = await _fetch_pages(
                client,
                parsed,
                secret,
                endpoint=parsed.accounts.endpoint,
                method=parsed.accounts.method,
                json_body=parsed.accounts.request_body or None,
                record_path=parsed.accounts.record_path,
                token=token,
            )
            snapshot.pages = pages
            for record in records:
                item, _ = map_record(record, parsed)
                if item is None:
                    snapshot.entries_skipped += 1
                else:
                    snapshot.accounts.append(item)
            catalog = parsed.entitlements
            if catalog and catalog.mode == "endpoint" and catalog.endpoint:
                entries, catalog_pages, _, _ = await _fetch_pages(
                    client,
                    parsed,
                    secret,
                    endpoint=catalog.endpoint,
                    record_path=catalog.record_path,
                    token=token,
                )
                snapshot.entitlement_pages = catalog_pages
                snapshot.pages += catalog_pages
                snapshot.entitlements.extend(_catalog_entries(entries, catalog.name_field, catalog))
    except WebApiConnectorError:
        raise
    except OutboundURLBlocked:
        raise
    except httpx.HTTPError as exc:
        raise WebApiConnectorError(f"Could not reach the API ({exc.__class__.__name__})") from exc
    return snapshot


def _catalog_entries(
    records: list[dict[str, Any]],
    name_field: str,
    catalog: Any,
) -> list[dict[str, Any]]:
    """Build entitlement catalog entries (name, display name, description, type)."""
    entries: list[dict[str, Any]] = []
    for record in records:
        name = _text(_lookup(record, name_field))
        if not name:
            continue
        entry: dict[str, Any] = {
            "name": name,
            "display_name": name,
            "description": _text(_lookup(record, catalog.description_field))
            if catalog.description_field
            else None,
            "entitlement_type": catalog.type,
            "attributes": {
                key: value for key, value in record.items() if not isinstance(value, (dict, list))
            },
        }
        if catalog.type_field:
            entry_type = _text(_lookup(record, catalog.type_field))
            if entry_type:
                entry["entitlement_type"] = entry_type
        entries.append(entry)
    return entries


__all__ = [
    "OutboundURLBlocked",
    "WebApiConfig",
    "WebApiConnectorError",
    "WebApiPreview",
    "WebApiSnapshot",
    "assert_base_url_allowed",
    "assert_target_allowed",
    "clear_token_cache",
    "extract_path",
    "fetch",
    "fetch_token",
    "map_record",
    "preview",
    "validate",
]
