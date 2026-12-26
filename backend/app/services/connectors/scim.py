"""SCIM 2.0 connector (RFC 7644): users, groups and membership as a read-only source.

- Auth per request: ``bearer``, ``basic`` or ``oauth2_client_credentials`` — the OAuth2 grant
  *is* the Web API connector's (token fetched once, cached, refreshed once on a 401).
- ``GET {base}/Users?startIndex=1&count=N[&filter=...]`` page by page; stop on a short page or
  when ``startIndex + page >= totalResults``. An empty directory is 0 accounts, not an error.
- ``GET {base}/Groups`` is the group catalog; membership comes from each user's ``groups[]``
  (default) or, with ``group_membership=group_members``, from each group's ``members[]``.
- Groups become entitlements named ``{entitlement_prefix}{displayName}`` and flow through the
  existing snapshot-apply pipeline.

The SSRF guard gates the base URL and the token URL before any request; the secret is
write-only and never reaches an error message or a log line; SCIM groups are **never**
classified privileged by the connector (manual override / catalog link — decisions.md, Phase O).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.core.net import OutboundURLBlocked, assert_outbound_url
from app.schemas.source import ScimConfig, WebApiConfig
from app.services.connectors import http_common, web_api
from app.services.connectors.delimited_file import MappedRecord
from app.services.connectors.scim_mapping import (
    apply_member_counts,
    build_user_record,
    dicts,
    group_entitlement,
    group_ref_name,
    membership_from_groups,
    public_record,
)

MAX_PAGES = 5000
PREVIEW_ROWS = 10
GROUP_TYPE = "group"
UNREACHABLE = "Could not reach the SCIM server"


class ScimConnectorError(ValueError):
    """Raised when a SCIM request, mapping or response is unusable (user-facing message)."""


@dataclass
class ScimSnapshot:
    """Result of one SCIM fetch."""

    accounts: list[MappedRecord] = field(default_factory=list)
    entitlements: list[dict[str, Any]] = field(default_factory=list)
    entries_skipped: int = 0
    pages: int = 0
    group_pages: int = 0
    groups: int = 0
    membership_mode: str = "user_groups"
    inactive_users: int = 0
    total_results: int = 0


# Tests (and only tests) inject a mock transport here; production always uses the network.
TRANSPORT_OVERRIDE: httpx.AsyncBaseTransport | None = None

_text = http_common.text


def clear_token_cache() -> None:
    """Drop cached OAuth2 tokens (shared with the Web API connector)."""
    web_api.clear_token_cache()


def _client(transport: httpx.AsyncBaseTransport | None) -> httpx.AsyncClient:
    return http_common.new_client(transport or TRANSPORT_OVERRIDE)


def assert_outbound_allowed(config: ScimConfig) -> None:
    """Refuse to send credentials to a private/non-HTTP base URL or token URL."""
    assert_outbound_url(config.base_url, field="base_url")
    if config.auth.type == "oauth2_client_credentials" and config.auth.token_url:
        assert_outbound_url(config.auth.token_url, field="auth.token_url")


def _web_api_view(config: ScimConfig) -> WebApiConfig:
    """The SCIM config as a Web API config, so the Web API OAuth2 machinery is reused as-is."""
    return WebApiConfig(
        base_url=config.base_url,
        auth=config.auth,
        allowed_hosts=list(config.resolved_allowed_hosts),
        accounts={"endpoint": "/Users", "field_map": {"native_id": "id"}},
        timeout_seconds=config.timeout_seconds,
    )


async def _fetch_token(
    config: ScimConfig, secret: str | None, client: httpx.AsyncClient, *, force: bool = False
) -> str:
    try:
        return await web_api.fetch_token(_web_api_view(config), secret, client, force=force)
    except web_api.WebApiConnectorError as exc:
        raise ScimConnectorError(str(exc)) from exc


def scim_error(response: httpx.Response, url: str, *secrets: str | None) -> ScimConnectorError:
    """Translate a SCIM error status into a clear message using the RFC 7644 ``detail``."""
    detail = http_common.redact(http_common.http_detail(response), *secrets)[:300]
    suffix = f": {detail}" if detail else ""
    status = response.status_code
    if status in (401, 403):
        return ScimConnectorError(f"SCIM authentication failed (HTTP {status}) from {url}{suffix}")
    if status == 404:
        return ScimConnectorError(f"SCIM endpoint not found (HTTP 404) at {url}{suffix}")
    if status == 429:
        return ScimConnectorError(f"The SCIM server is throttling requests (HTTP 429){suffix}")
    return ScimConnectorError(f"The SCIM request failed (HTTP {status}) from {url}{suffix}")


def _auth(
    config: ScimConfig, secret: str | None, token: str | None
) -> tuple[dict[str, str], httpx.BasicAuth | None]:
    """Headers / basic auth for one request (the secret never lands in a logged dict)."""
    if config.auth.type == "basic":
        return {}, httpx.BasicAuth(config.auth.username or "", secret or "")
    if config.auth.type == "bearer":
        return {"Authorization": f"Bearer {secret or ''}"}, None
    return ({"Authorization": f"Bearer {token}"}, None) if token else ({}, None)


async def _request_json(
    client: httpx.AsyncClient,
    url: str,
    config: ScimConfig,
    *,
    secret: str | None,
    token: str | None = None,
    params: dict[str, Any] | None = None,
    redirects: int = 0,
) -> Any:
    """One authenticated GET: host allow-list, redirect cap, size cap, JSON decode."""
    host = (urlsplit(url).hostname or "").lower()
    if host not in config.resolved_allowed_hosts:
        raise ScimConnectorError(
            f"url host '{host}' is not allowed; add allowed_hosts to permit it"
        )
    assert_outbound_url(url, field="url")
    headers, basic = _auth(config, secret, token)
    try:
        response = await client.request("GET", url, params=params, headers=headers, auth=basic)
    except httpx.TimeoutException as exc:
        raise ScimConnectorError(
            f"The SCIM server timed out after {config.timeout_seconds:g}s"
        ) from exc
    except httpx.HTTPError as exc:
        raise ScimConnectorError(f"{UNREACHABLE} ({exc.__class__.__name__})") from exc
    if response.status_code in http_common.REDIRECT_STATUSES:
        target = http_common.redirect_target(response, url)
        if not target or redirects >= http_common.MAX_REDIRECTS:
            raise ScimConnectorError(
                "The SCIM server redirected without a usable Location "
                f"(HTTP {response.status_code})"
            )
        return await _request_json(
            client,
            target,
            config,
            secret=secret,
            token=token,
            params=params,
            redirects=redirects + 1,
        )
    try:
        http_common.check_response_size(response)
    except ValueError as exc:
        raise ScimConnectorError(str(exc)) from exc
    if response.status_code >= 400:
        raise scim_error(response, url, secret, token)
    try:
        return response.json() if response.content else {}
    except ValueError as exc:
        raise ScimConnectorError(
            f"The SCIM server returned a non-JSON response from {url}"
        ) from exc


async def _get_json(
    client: httpx.AsyncClient,
    config: ScimConfig,
    secret: str | None,
    url: str,
    *,
    params: dict[str, Any] | None,
    token: str | None,
) -> tuple[Any, str | None]:
    """GET with an OAuth2 refresh exactly once when the server rejects the token."""
    try:
        payload = await _request_json(
            client, url, config, secret=secret, token=token, params=params
        )
    except ScimConnectorError as exc:
        if config.auth.type != "oauth2_client_credentials" or "401" not in str(exc):
            raise
        token = await _fetch_token(config, secret, client, force=True)
        payload = await _request_json(
            client, url, config, secret=secret, token=token, params=params
        )
    return payload, token


# ---- Paging ----
def _parse_list(payload: Any) -> tuple[list[dict[str, Any]], int, int, int]:
    """``(resources, totalResults, itemsPerPage, startIndex)`` of one SCIM list page."""
    if not isinstance(payload, dict):
        raise ScimConnectorError("The SCIM list response is not a JSON object")
    resources = payload.get("Resources") or []
    if not isinstance(resources, list):
        raise ScimConnectorError("The SCIM list response field 'Resources' is not an array")
    try:
        total = int(payload.get("totalResults") or 0)
        per_page = int(payload.get("itemsPerPage") or len(resources))
        start = int(payload.get("startIndex") or 1)
    except (TypeError, ValueError) as exc:
        raise ScimConnectorError("The SCIM list response has non-numeric paging fields") from exc
    return dicts(resources), total, per_page, start


async def _list_all(
    client: httpx.AsyncClient,
    config: ScimConfig,
    secret: str | None,
    url: str,
    *,
    extra_params: dict[str, Any] | None = None,
    token: str | None = None,
    max_pages: int | None = None,
) -> tuple[list[dict[str, Any]], int, int, str | None]:
    """Page a SCIM list endpoint; returns ``(resources, pages, total_results, token)``.

    ``totalResults`` is authoritative when the server publishes it: paging continues until the
    next ``startIndex`` passes it, so a server that narrows pages below ``count`` still yields
    every resource. Without a total (or with ``0``) an empty or short page ends the walk. A
    page that does not advance ``startIndex`` ends it too (loop guard).
    """
    limit = min(max_pages or MAX_PAGES, MAX_PAGES)
    collected: list[dict[str, Any]] = []
    start = 1
    pages = 0
    total = 0
    while pages < limit:
        params: dict[str, Any] = {"startIndex": start, "count": config.page_size}
        if extra_params:
            params.update(extra_params)
        payload, token = await _get_json(client, config, secret, url, params=params, token=token)
        resources, reported_total, per_page, echoed_start = _parse_list(payload)
        pages += 1
        collected.extend(resources)
        total = reported_total or total
        next_start = max(echoed_start, start) + len(resources)
        if not resources or next_start <= start:
            break
        if total:
            if next_start > total:
                break
        elif len(resources) < config.page_size or per_page < config.page_size:
            break
        start = next_start
    return collected, pages, total, token


# ---- Public API: validate / fetch ----
async def validate(
    config: dict[str, Any] | ScimConfig,
    secret: str | None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Test the connection with step results: auth -> Users page 1 -> Groups page 1."""
    parsed = config if isinstance(config, ScimConfig) else ScimConfig.model_validate(config)
    assert_outbound_allowed(parsed)
    started = time.monotonic()
    steps: list[dict[str, Any]] = []
    preview = {"startIndex": 1, "count": min(parsed.page_size, PREVIEW_ROWS)}
    try:
        async with _client(transport) as client:
            token: str | None = None
            if parsed.auth.type == "oauth2_client_credentials":
                token = await _fetch_token(parsed, secret, client, force=True)
                steps.append({"step": "token", "ok": True, "message": "OAuth2 token acquired"})
            params = {**preview, **({"filter": parsed.user_filter} if parsed.user_filter else {})}
            payload, token = await _get_json(
                client, parsed, secret, parsed.users_url(), params=params, token=token
            )
            users, user_total, _, _ = _parse_list(payload)
            group_payload, _ = await _get_json(
                client, parsed, secret, parsed.groups_url(), params=dict(preview), token=token
            )
            groups, group_total, _, _ = _parse_list(group_payload)
            for name, label, rows, total in (
                ("users", "Users", users, user_total),
                ("groups", "Groups", groups, group_total),
            ):
                steps.append(
                    {
                        "step": name,
                        "ok": True,
                        "message": f"{label} page 1 returned {len(rows)} of {total}",
                        "count": len(rows),
                        "total": total,
                    }
                )
    except (ScimConnectorError, web_api.WebApiConnectorError) as exc:
        raise ScimConnectorError(str(exc)) from exc
    except OutboundURLBlocked:
        raise
    except httpx.HTTPError as exc:
        raise ScimConnectorError(f"{UNREACHABLE} ({exc.__class__.__name__})") from exc
    latency_ms = int((time.monotonic() - started) * 1000)
    records = [record for record in (build_user_record(user)[0] for user in users) if record]
    return {
        "ok": True,
        "message": f"Connected: {user_total} user(s), {group_total} group(s) ({latency_ms} ms)",
        "steps": steps,
        "sample_count": len(records),
        "records": [public_record(record) for record in records],
        "total_results": user_total,
        "groups": group_total,
        "membership_mode": parsed.group_membership,
        "auth_type": parsed.auth.type,
        "base_url": parsed.base_url,
        "latency_ms": latency_ms,
        "warnings": [],
    }


async def fetch(
    config: dict[str, Any] | ScimConfig,
    secret: str | None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> ScimSnapshot:
    """Fetch every user and group (and membership) from the SCIM server."""
    parsed = config if isinstance(config, ScimConfig) else ScimConfig.model_validate(config)
    assert_outbound_allowed(parsed)
    snapshot = ScimSnapshot(membership_mode=parsed.group_membership)
    try:
        async with _client(transport) as client:
            token: str | None = None
            if parsed.auth.type == "oauth2_client_credentials":
                token = await _fetch_token(parsed, secret, client)
            extra = {"filter": parsed.user_filter} if parsed.user_filter else None
            users, snapshot.pages, snapshot.total_results, token = await _list_all(
                client, parsed, secret, parsed.users_url(), extra_params=extra, token=token
            )
            groups, snapshot.group_pages, _, token = await _list_all(
                client, parsed, secret, parsed.groups_url(), token=token
            )
            snapshot.pages += snapshot.group_pages
            snapshot.groups = len(groups)
            from_groups = parsed.group_membership == "group_members"
            membership = membership_from_groups(groups) if from_groups else {}
            snapshot.entitlements = [
                entry
                for entry in (
                    group_entitlement(group, parsed.entitlement_prefix, 0) for group in groups
                )
                if entry is not None
            ]
            for user in users:
                record, inactive = build_user_record(user)
                if record is None:
                    snapshot.entries_skipped += 1
                    continue
                if inactive:
                    snapshot.inactive_users += 1
                    if not parsed.include_inactive:
                        continue
                names = (
                    membership.get(record.native_id, [])
                    if from_groups
                    else [name for name in map(group_ref_name, dicts(user.get("groups"))) if name]
                )
                for name in names:
                    qualified = f"{parsed.entitlement_prefix}{name}"
                    record.entitlements.append(qualified)
                    record.entitlement_types[qualified] = GROUP_TYPE
                snapshot.accounts.append(record)
    except ScimConnectorError:
        raise
    except web_api.WebApiConnectorError as exc:
        raise ScimConnectorError(str(exc)) from exc
    except OutboundURLBlocked:
        raise
    except httpx.HTTPError as exc:
        raise ScimConnectorError(f"{UNREACHABLE} ({exc.__class__.__name__})") from exc
    apply_member_counts(snapshot.accounts, snapshot.entitlements)
    return snapshot
