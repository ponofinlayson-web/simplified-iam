"""Microsoft Entra ID connector: Graph aggregation over a client-credentials app registration.

Flow
----
1. ``POST {token_url}`` with ``grant_type=client_credentials`` and scope
   ``https://graph.microsoft.com/.default``. The token is cached in-process with its expiry
   and refreshed **once** on a 401.
2. ``GET /users?$select=…&$top=page_size`` following ``@odata.nextLink``.
3. ``GET /groups`` (optionally filtered by ``groupTypes``), then memberships — either
   ``GET /groups/{id}/members`` or ``GET /users/{id}/memberOf`` depending on which needs fewer
   requests for the current data shape (see :func:`_membership_mode`).
4. ``GET /users/{id}/appRoleAssignments`` plus one service-principal lookup per distinct
   resource, when ``include_app_roles`` is on.
5. ``GET /users/{id}/transitiveMemberOf/microsoft.graph.directoryRole`` per user, when
   ``include_directory_roles`` is on: one ``role`` entitlement per directory role, carrying
   ``catalog_key = microsoft-entra-id/<template id>`` so the role catalog links it at
   confidence 1.0.

Security notes
--------------
- The client secret is write-only: it is sent to the token endpoint and never logged, never
  returned and never put in an error message.
- Access tokens are held in memory only and never logged.
- A 429 is retried once, honouring ``Retry-After``.
- Timeouts come from ``SIA_HTTP_TIMEOUT_SECONDS``.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.core.net import assert_outbound_url
from app.schemas.source import EntraConfig
from app.services.connectors import http_common
from app.services.connectors.delimited_file import MappedRecord

logger = logging.getLogger("simplified-iam.entra")

GRAPH_SCOPE = "https://graph.microsoft.com/.default"
TOKEN_EXPIRY_MARGIN_SECONDS = http_common.TOKEN_EXPIRY_MARGIN_SECONDS
MAX_PAGES = 5000
APP_ROLE_TYPE = "app_role"
DIRECTORY_ROLE_TYPE = "role"
GROUP_TYPE = "group"
DIRECTORY_ROLE_VENDOR = "microsoft-entra-id"


class EntraConnectorError(ValueError):
    """Raised when an Entra connection, token or Graph request fails (user-facing message)."""


class EntraResyncRequired(EntraConnectorError):
    """Raised when a delta link has expired and Graph asks for a full resync."""


@dataclass
class EntraSnapshot:
    """Result of one Graph fetch."""

    accounts: list[MappedRecord] = field(default_factory=list)
    entitlements: list[dict[str, Any]] = field(default_factory=list)
    entries_skipped: int = 0
    pages: int = 0
    membership_requests: int = 0
    app_roles: int = 0
    directory_roles: int = 0
    membership_mode: str = "group_members"
    # Phase O2: delta counters + the new link(s) to persist (empty for a plain full read).
    delta: dict[str, Any] = field(default_factory=dict)


_CachedToken = http_common.CachedToken


# (token_url, client_id) → token. Tokens are process-local and never persisted.
_TOKEN_CACHE: dict[tuple[str, str], _CachedToken] = {}
# Tests (and only tests) inject a mock transport here; production always uses the network.
TRANSPORT_OVERRIDE: httpx.AsyncBaseTransport | None = None


def clear_token_cache() -> None:
    """Drop cached tokens (used by tests and after a configuration change)."""
    _TOKEN_CACHE.clear()


_redact = http_common.redact


def _client(transport: httpx.AsyncBaseTransport | None) -> httpx.AsyncClient:
    return http_common.new_client(transport or TRANSPORT_OVERRIDE)


def assert_outbound_allowed(config: EntraConfig) -> None:
    """Refuse to send the client secret or an access token to a private/non-HTTP target."""
    assert_outbound_url(config.token_url(), field="authority")
    assert_outbound_url(config.graph_base, field="graph_base")


def _token_error(response: httpx.Response) -> EntraConnectorError:
    """Translate an OAuth error response into a clear, non-leaking message."""
    payload: dict[str, Any] = {}
    try:
        body = response.json()
        if isinstance(body, dict):
            payload = body
    except ValueError:
        payload = {}
    error = str(payload.get("error") or "").strip()
    description = str(payload.get("error_description") or "").strip()
    codes = [part.split(":")[0].strip() for part in description.split()] if description else []
    aadsts = next((code for code in codes if code.startswith("AADSTS")), "")
    if "invalid_client" in error or "AADSTS7000215" in aadsts or "AADSTS7000222" in aadsts:
        return EntraConnectorError(
            "Entra rejected the app registration: check the client id and client secret"
        )
    if "AADSTS700016" in aadsts:
        return EntraConnectorError(
            "Entra app registration not found in this tenant: check the client id (application id)"
        )
    if "AADSTS90002" in aadsts or "unauthorized_client" in error:
        return EntraConnectorError("Entra tenant not found: check the tenant id and authority")
    if "invalid_scope" in error or "AADSTS70011" in aadsts:
        return EntraConnectorError(
            "Entra rejected the scope: grant the application User.Read.All and Group.Read.All"
        )
    if response.status_code in (401, 400):
        return EntraConnectorError(
            "Entra authentication failed: check the tenant id, client id and client secret"
        )
    return EntraConnectorError(f"Entra token request failed (HTTP {response.status_code})")


async def _request_json(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    token: str | None = None,
    params: dict[str, Any] | None = None,
    data: dict[str, Any] | None = None,
    allow_statuses: tuple[int, ...] = (),
) -> tuple[httpx.Response, Any]:
    """One request with a single 429 retry honouring ``Retry-After``."""
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        response = await client.request(method, url, params=params, data=data, headers=headers)
        if response.status_code == 429:
            delay = _retry_after_seconds(response)
            await asyncio.sleep(delay)
            response = await client.request(method, url, params=params, data=data, headers=headers)
    except httpx.HTTPError as exc:
        raise EntraConnectorError(
            f"Could not reach Microsoft Graph ({exc.__class__.__name__})"
        ) from exc
    if response.status_code >= 400 and response.status_code not in allow_statuses:
        raise await _http_error(response, url)
    try:
        payload = response.json() if response.content else {}
    except ValueError as exc:
        raise EntraConnectorError(f"Entra returned a non-JSON response from {url}") from exc
    return response, payload


def _retry_after_seconds(response: httpx.Response) -> float:
    """Parse ``Retry-After`` (seconds or HTTP date); falls back to a short pause."""
    raw = response.headers.get("retry-after")
    if raw:
        try:
            return max(0.0, min(float(raw), 30.0))
        except ValueError:
            pass
    retry_after = response.headers.get("x-ms-retry-after-ms")
    if retry_after:
        try:
            return max(0.0, min(float(retry_after) / 1000.0, 30.0))
        except ValueError:
            pass
    return 1.0


async def _http_error(response: httpx.Response, url: str) -> EntraConnectorError:
    """Map a Graph error payload to a readable message (never includes the token)."""
    message = ""
    code = ""
    try:
        body = response.json()
        if isinstance(body, dict):
            error = body.get("error") or {}
            if isinstance(error, dict):
                message = str(error.get("message") or "")
                code = str(error.get("code") or "")
            elif isinstance(error, str):
                message = error
    except ValueError:
        message = ""
    if "resyncrequired" in code.lower() or "resyncrequired" in message.lower():
        return EntraResyncRequired("Entra delta link expired; a full resync is required")
    if response.status_code == 401:
        return EntraConnectorError(
            "Entra rejected the access token (401): the app registration may be missing "
            "Directory.Read.All / User.Read.All consent"
        )
    if response.status_code == 403:
        return EntraConnectorError(
            "Entra denied the Graph request (403): grant the required application permissions "
            "and admin consent"
        )
    if response.status_code == 429:
        return EntraConnectorError("Entra is throttling requests (429); retry later")
    detail = f": {message}" if message else ""
    return EntraConnectorError(f"Entra request failed (HTTP {response.status_code}){detail}")


async def fetch_token(
    config: EntraConfig,
    secret: str | None,
    client: httpx.AsyncClient,
    *,
    force: bool = False,
) -> str:
    """Return a cached access token or request a new one with client credentials."""
    if not (secret or "").strip():
        raise EntraConnectorError("client secret is required")
    key = (config.token_url(), config.client_id)
    cached = _TOKEN_CACHE.get(key)
    if cached is not None and not force and cached.expires_at > time.monotonic():
        return cached.access_token
    try:
        response = await client.post(
            config.token_url(),
            data={
                "grant_type": "client_credentials",
                "client_id": config.client_id,
                "client_secret": secret,
                "scope": GRAPH_SCOPE,
            },
            headers={"Accept": "application/json"},
        )
    except httpx.HTTPError as exc:
        raise EntraConnectorError(
            f"Could not reach the Entra authority ({exc.__class__.__name__})"
        ) from exc
    if response.status_code >= 400:
        raise _token_error(response)
    try:
        payload = response.json()
    except ValueError as exc:
        raise EntraConnectorError("Entra token endpoint returned a non-JSON response") from exc
    token = str(payload.get("access_token") or "")
    if not token:
        raise EntraConnectorError("Entra token response did not include an access_token")
    expires_in = int(payload.get("expires_in") or 3600)
    _TOKEN_CACHE[key] = _CachedToken(
        access_token=token,
        expires_at=time.monotonic() + max(0, expires_in - TOKEN_EXPIRY_MARGIN_SECONDS),
    )
    return token


async def _get_async(
    client: httpx.AsyncClient,
    token: str,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    allow_statuses: tuple[int, ...] = (),
) -> tuple[httpx.Response, Any]:
    """Single authenticated GET (429 retried once by :func:`_request_json`)."""
    return await _request_json(
        client, "GET", url, token=token, params=params, allow_statuses=allow_statuses
    )


async def _paged(
    client: httpx.AsyncClient,
    token: str,
    url: str,
    *,
    params: dict[str, Any] | None,
    counter: dict[str, int],
) -> list[dict[str, Any]]:
    """Follow ``@odata.nextLink`` and return the concatenated ``value`` list."""
    items: list[dict[str, Any]] = []
    next_url: str | None = url
    next_params: dict[str, Any] | None = params
    while next_url:
        counter["pages"] += 1
        if counter["pages"] > MAX_PAGES:  # pragma: no cover - defensive
            raise EntraConnectorError("Entra pagination exceeded the page limit")
        _, payload = await _get_async(client, token, next_url, params=next_params)
        value = payload.get("value") if isinstance(payload, dict) else None
        for entry in value or []:
            if isinstance(entry, dict):
                items.append(entry)
        next_link = payload.get("@odata.nextLink") if isinstance(payload, dict) else None
        next_url = str(next_link) if next_link else None
        # A nextLink already carries the query string; sending params again duplicates it.
        next_params = None
    return items


def _text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _with_sign_in_activity(user_select: str) -> str:
    """``signInActivity`` is always requested: it carries the last sign-in time (Phase I)."""
    fields = [item.strip() for item in user_select.split(",") if item.strip()]
    if "signInActivity" not in fields:
        fields.append("signInActivity")
    return ",".join(fields)


def _build_user_record(user: dict[str, Any]) -> MappedRecord | None:
    """Map one Graph user to an account record."""
    native_id = _text(user.get("id"))
    if not native_id:
        return None
    upn = _text(user.get("userPrincipalName"))
    mail = _text(user.get("mail"))
    record = MappedRecord(
        native_id=native_id,
        account_name=upn or mail or native_id,
        display_name=_text(user.get("displayName")) or upn or native_id,
        email=mail or upn,
        first_name=_text(user.get("givenName")),
        last_name=_text(user.get("surname")),
        title=_text(user.get("jobTitle")),
        department=_text(user.get("department")),
        location=_text(user.get("officeLocation")),
    )
    passthrough = {key: value for key, value in user.items() if value not in (None, "")}
    passthrough["is_active"] = bool(user.get("accountEnabled", True))
    passthrough["userPrincipalName"] = upn
    passthrough["displayName"] = record.display_name
    # Phase I: the risk engine reads a flat ``lastSignInDateTime``; Graph nests it under
    # ``signInActivity``. Only a non-empty value lands (an empty object stays "unknown").
    sign_in = user.get("signInActivity")
    if isinstance(sign_in, dict) and _text(sign_in.get("lastSignInDateTime")):
        passthrough["lastSignInDateTime"] = _text(sign_in.get("lastSignInDateTime"))
    record.attributes = passthrough
    return record


def _group_entitlement(group: dict[str, Any], member_count: int) -> dict[str, Any]:
    """Build one catalog entry for a security/M365 group."""
    name = _text(group.get("displayName")) or _text(group.get("id")) or "group"
    return {
        "name": name,
        "display_name": name,
        "description": _text(group.get("description")),
        "entitlement_type": GROUP_TYPE,
        "attributes": {
            "group_id": _text(group.get("id")),
            "group_types": [str(item) for item in group.get("groupTypes") or []],
            "mail_enabled": bool(group.get("mailEnabled", False)),
            "security_enabled": bool(group.get("securityEnabled", False)),
            "mail_nickname": _text(group.get("mailNickname")),
        },
        "member_count": member_count,
    }


def _membership_mode(user_count: int, group_count: int) -> str:
    """Pick the cheaper membership strategy: one request per group, or one per user.

    ``GET /groups/{id}/members`` costs ``len(groups)`` requests and also returns members of
    groups with no users; ``GET /users/{id}/memberOf`` costs ``len(users)``. A tenant normally
    has more groups than users only in small demos, so the connector picks whichever issues
    fewer requests and reports the choice in the snapshot.
    """
    if group_count and group_count <= user_count:
        return "group_members"
    return "user_member_of"


async def _memberships_from_groups(
    client: httpx.AsyncClient,
    parsed: EntraConfig,
    secret: str | None,
    groups: list[dict[str, Any]],
    page_size: int,
) -> dict[str, list[str]]:
    """``GET /groups/{id}/members`` → {user_id: [group names]}."""
    token = await fetch_token(parsed, secret, client)
    membership: dict[str, list[str]] = {}
    for group in groups:
        counter: dict[str, int] = {"pages": 0}
        members = await _paged(
            client,
            token,
            f"{parsed.graph_base}/groups/{group.get('id')}/members",
            params={"$select": "id", "$top": page_size},
            counter=counter,
        )
        name = _text(group.get("displayName")) or _text(group.get("id")) or "group"
        for member in members:
            member_id = _text(member.get("id"))
            if member_id:
                membership.setdefault(member_id, []).append(name)
    return membership


async def _memberships_from_users(
    client: httpx.AsyncClient,
    parsed: EntraConfig,
    secret: str | None,
    users: list[dict[str, Any]],
    page_size: int,
) -> dict[str, list[str]]:
    """``GET /users/{id}/memberOf`` → {user_id: [group names]}."""
    token = await fetch_token(parsed, secret, client)
    membership: dict[str, list[str]] = {}
    for user in users:
        user_id = _text(user.get("id"))
        if not user_id:
            continue
        counter: dict[str, int] = {"pages": 0}
        groups = await _paged(
            client,
            token,
            f"{parsed.graph_base}/users/{user_id}/memberOf",
            params={"$select": "id,displayName", "$top": page_size},
            counter=counter,
        )
        names = [name for name in (_text(group.get("displayName")) for group in groups) if name]
        if names:
            membership[user_id] = names
    return membership


async def _app_role_catalog(
    client: httpx.AsyncClient,
    parsed: EntraConfig,
    token: str,
    resource_ids: set[str],
) -> dict[tuple[str, str], dict[str, Any]]:
    """Resolve app-role ids to display names, one service-principal read per resource."""
    catalog: dict[tuple[str, str], dict[str, Any]] = {}
    for resource_id in sorted(resource_ids):
        _, principal = await _get_async(
            client,
            token,
            f"{parsed.graph_base}/servicePrincipals/{resource_id}",
            params={"$select": "id,displayName,appRoles"},
        )
        resource_name = _text(principal.get("displayName")) or resource_id
        for app_role in principal.get("appRoles") or []:
            role_id = _text(app_role.get("id"))
            role_name = _text(app_role.get("displayName")) or _text(app_role.get("value"))
            if not role_id or not role_name:
                continue
            catalog[(resource_id, role_id)] = {
                "name": role_name,
                "resource": resource_name,
                "description": _text(app_role.get("description")),
            }
    return catalog


def _app_role_name(entry: dict[str, Any], used: dict[str, str]) -> str:
    """Name an app-role entitlement, disambiguating identical role names across resources."""
    base = entry["name"]
    owner = used.get(base)
    if owner is None:
        used[base] = entry["resource"]
        return base
    if owner == entry["resource"]:
        return base
    qualified = f"{entry['resource']}: {base}"
    used[qualified] = entry["resource"]
    return qualified


async def _fetch_app_roles(
    client: httpx.AsyncClient,
    parsed: EntraConfig,
    secret: str | None,
    users: list[dict[str, Any]],
    page_size: int,
) -> tuple[dict[str, list[str]], list[dict[str, Any]], int]:
    """Collect app-role assignments per user and the resulting entitlement catalog."""
    token = await fetch_token(parsed, secret, client)
    raw: dict[str, list[tuple[str, str]]] = {}
    resource_ids: set[str] = set()
    for user in users:
        user_id = _text(user.get("id"))
        if not user_id:
            continue
        counter: dict[str, int] = {"pages": 0}
        assignments = await _paged(
            client,
            token,
            f"{parsed.graph_base}/users/{user_id}/appRoleAssignments",
            params={"$select": "appRoleId,resourceId,resourceDisplayName", "$top": page_size},
            counter=counter,
        )
        for assignment in assignments:
            resource_id = _text(assignment.get("resourceId"))
            role_id = _text(assignment.get("appRoleId"))
            if not resource_id or not role_id:
                continue
            resource_ids.add(resource_id)
            raw.setdefault(user_id, []).append((resource_id, role_id))
    if not raw:
        return {}, [], 0
    resolved = await _app_role_catalog(client, parsed, token, resource_ids)
    per_user: dict[str, list[str]] = {}
    catalog: list[dict[str, Any]] = []
    used: dict[str, str] = {}
    emitted: set[str] = set()
    for user_id, pairs in raw.items():
        for resource_id, role_id in pairs:
            entry = resolved.get((resource_id, role_id))
            if entry is None:
                entry = {
                    "name": role_id,
                    "resource": resource_id,
                    "description": None,
                }
            name = _app_role_name(entry, used)
            per_user.setdefault(user_id, []).append(name)
            if name not in emitted:
                emitted.add(name)
                catalog.append(
                    {
                        "name": name,
                        "display_name": name,
                        "description": entry.get("description"),
                        "entitlement_type": APP_ROLE_TYPE,
                        "attributes": {
                            "app_role_id": role_id,
                            "resource_id": resource_id,
                            "resource_display_name": entry.get("resource"),
                        },
                    }
                )
    return per_user, catalog, len(raw)


async def _fetch_directory_roles(
    client: httpx.AsyncClient,
    parsed: EntraConfig,
    secret: str | None,
    users: list[dict[str, Any]],
    page_size: int,
) -> tuple[dict[str, list[str]], list[dict[str, Any]], int]:
    """Collect active directory-role assignments per user and the resulting entitlements.

    PIM eligible (but not active) assignments are out of scope: the Graph endpoint only
    returns roles the user is actively assigned to.
    """
    per_user: dict[str, list[str]] = {}
    catalog: list[dict[str, Any]] = []
    seen: dict[str, dict[str, Any]] = {}
    assigned = 0
    for user in users:
        user_id = _text(user.get("id"))
        if not user_id:
            continue
        counter: dict[str, int] = {"pages": 0}
        roles = await _paged_with_refresh(
            client,
            parsed,
            secret,
            f"{parsed.graph_base}/users/{user_id}/transitiveMemberOf/microsoft.graph.directoryRole",
            {"$select": "id,displayName,description,roleTemplateId", "$top": page_size},
            counter,
        )
        for role in roles:
            template_id = _text(role.get("roleTemplateId"))
            name = _text(role.get("displayName"))
            if not template_id or not name:
                continue
            assigned += 1
            per_user.setdefault(user_id, []).append(name)
            if name in seen:
                continue
            entry = {
                "name": name,
                "display_name": name,
                "description": _text(role.get("description")) or None,
                "entitlement_type": DIRECTORY_ROLE_TYPE,
                "attributes": {
                    "role_template_id": template_id,
                    "assignment_type": "active",
                    "catalog_key": f"{DIRECTORY_ROLE_VENDOR}/{template_id}",
                },
            }
            seen[name] = entry
            catalog.append(entry)
    return per_user, catalog, assigned


async def fetch(
    config: dict[str, Any] | EntraConfig,
    secret: str | None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    delta: dict[str, Any] | None = None,
) -> EntraSnapshot:
    """Fetch users, groups, memberships, app roles and directory roles from Microsoft Graph.

    When ``delta`` is supplied (and the config enables delta aggregation), the connector
    talks to ``/users/delta`` and ``/groups/delta`` instead of the full collections: a first
    call returns a full snapshot plus a delta link, later calls return only changed objects.
    """
    parsed = config if isinstance(config, EntraConfig) else EntraConfig.model_validate(config)
    assert_outbound_allowed(parsed)
    if parsed.delta_enabled and delta is not None:
        return await _fetch_with_delta(parsed, secret, transport, delta)
    snapshot = EntraSnapshot()
    try:
        async with _client(transport) as client:
            graph = parsed.graph_base
            counter: dict[str, int] = {"pages": 0}
            # ``user_select`` is persisted per source, so a source created before Phase I keeps
            # its old ``$select``; ``signInActivity`` is unioned in so the dormant signal has data.
            user_select = _with_sign_in_activity(parsed.user_select)
            users = await _paged_with_refresh(
                client,
                parsed,
                secret,
                f"{graph}/users",
                {"$select": user_select, "$top": parsed.page_size},
                counter,
            )
            snapshot.pages = counter["pages"]
            groups: list[dict[str, Any]] = []
            membership: dict[str, list[str]] = {}
            if parsed.include_groups:
                group_params: dict[str, Any] = {
                    "$select": "id,displayName,description,groupTypes,mailEnabled,"
                    "securityEnabled,mailNickname",
                    "$top": parsed.page_size,
                }
                group_filter = parsed.group_filter()
                if group_filter:
                    group_params["$filter"] = group_filter
                group_counter: dict[str, int] = {"pages": 0}
                groups = await _paged_with_refresh(
                    client, parsed, secret, f"{graph}/groups", group_params, group_counter
                )
                snapshot.pages += group_counter["pages"]
                snapshot.membership_mode = _membership_mode(len(users), len(groups))
                if snapshot.membership_mode == "group_members":
                    membership = await _memberships_from_groups(
                        client, parsed, secret, groups, parsed.page_size
                    )
                    snapshot.membership_requests = len(groups)
                else:
                    membership = await _memberships_from_users(
                        client, parsed, secret, users, parsed.page_size
                    )
                    snapshot.membership_requests = len(users)
            app_roles_per_user: dict[str, list[str]] = {}
            if parsed.include_app_roles:
                app_roles_per_user, app_role_catalog, assigned = await _fetch_app_roles(
                    client, parsed, secret, users, parsed.page_size
                )
                snapshot.entitlements.extend(app_role_catalog)
                snapshot.app_roles = assigned
            if parsed.include_directory_roles:
                roles_per_user, role_catalog, assigned_roles = await _fetch_directory_roles(
                    client, parsed, secret, users, parsed.page_size
                )
                for user_id, names in roles_per_user.items():
                    app_roles_per_user.setdefault(user_id, []).extend(names)
                snapshot.entitlements.extend(role_catalog)
                snapshot.directory_roles = assigned_roles
    except EntraConnectorError:
        raise
    except httpx.HTTPError as exc:
        raise EntraConnectorError(
            f"Could not reach Microsoft Graph ({exc.__class__.__name__})"
        ) from exc
    _assemble_snapshot(snapshot, users, groups, membership, app_roles_per_user)
    return snapshot


async def _delta_paged(
    client: httpx.AsyncClient,
    token: str,
    url: str,
    *,
    counter: dict[str, int],
) -> tuple[list[dict[str, Any]], list[str], str | None]:
    """Follow ``@odata.nextLink`` to exhaustion on a ``/delta`` collection.

    Returns ``(changed_objects, removed_ids, delta_link)``. Removed objects arrive as
    ``{"@removed": {...}, "id": ...}`` and are returned separately so the caller can feed
    the deletion guard rather than silently hard-deleting them.
    """
    items: list[dict[str, Any]] = []
    removed: list[str] = []
    delta_link: str | None = None
    next_url: str | None = url
    while next_url:
        counter["pages"] += 1
        if counter["pages"] > MAX_PAGES:  # pragma: no cover - defensive
            raise EntraConnectorError("Entra pagination exceeded the page limit")
        _, payload = await _get_async(client, token, next_url)
        value = payload.get("value") if isinstance(payload, dict) else None
        for entry in value or []:
            if not isinstance(entry, dict):
                continue
            if "@removed" in entry:
                removed_id = _text(entry.get("id"))
                if removed_id:
                    removed.append(removed_id)
                continue
            items.append(entry)
        if isinstance(payload, dict):
            next_link = payload.get("@odata.nextLink")
            delta_link = payload.get("@odata.deltaLink")
        else:
            next_link = None
        next_url = str(next_link) if next_link else None
    return items, removed, delta_link


async def _fetch_with_delta(
    parsed: EntraConfig,
    secret: str | None,
    transport: httpx.AsyncBaseTransport | None,
    delta: dict[str, Any],
) -> EntraSnapshot:
    """Delta query for ``/users/delta`` + ``/groups/delta`` (full fallback on resyncRequired)."""
    snapshot = EntraSnapshot()
    snapshot.membership_mode = "user_member_of"
    users_link = str(delta.get("users_delta_link") or "") or None
    groups_link = str(delta.get("groups_delta_link") or "") or None
    graph = parsed.graph_base
    try:
        async with _client(transport) as client:
            token = await fetch_token(parsed, secret, client)
            counter: dict[str, int] = {"pages": 0}
            changed_users: list[dict[str, Any]]
            removed_users: list[str]
            new_users_link: str | None
            used_users_delta = users_link is not None
            try:
                changed_users, removed_users, new_users_link = await _delta_paged(
                    client, token, users_link or f"{graph}/users/delta", counter=counter
                )
            except EntraResyncRequired:
                # Expired delta link: fall back to a full delta read (no stored link).
                changed_users, removed_users, new_users_link = await _delta_paged(
                    client, token, f"{graph}/users/delta", counter=counter
                )
                used_users_delta = False
            snapshot.pages = counter["pages"]

            changed_groups: list[dict[str, Any]] = []
            new_groups_link: str | None = groups_link
            if parsed.include_groups:
                group_counter: dict[str, int] = {"pages": 0}
                try:
                    changed_groups, _, new_groups_link = await _delta_paged(
                        client, token, groups_link or f"{graph}/groups/delta", counter=group_counter
                    )
                except EntraResyncRequired:
                    changed_groups, _, new_groups_link = await _delta_paged(
                        client, token, f"{graph}/groups/delta", counter=group_counter
                    )
                snapshot.pages += group_counter["pages"]

            # Membership and role assignments are resolved per *changed* user only; unchanged
            # users keep the memberships already aggregated on their accounts.
            membership: dict[str, list[str]] = {}
            if changed_users:
                membership = await _memberships_from_users(
                    client, parsed, secret, changed_users, parsed.page_size
                )
                snapshot.membership_requests = len(changed_users)
            app_roles_per_user: dict[str, list[str]] = {}
            if parsed.include_app_roles and changed_users:
                app_roles_per_user, app_role_catalog, assigned = await _fetch_app_roles(
                    client, parsed, secret, changed_users, parsed.page_size
                )
                snapshot.entitlements.extend(app_role_catalog)
                snapshot.app_roles = assigned
            if parsed.include_directory_roles and changed_users:
                roles_per_user, role_catalog, assigned_roles = await _fetch_directory_roles(
                    client, parsed, secret, changed_users, parsed.page_size
                )
                for user_id, names in roles_per_user.items():
                    app_roles_per_user.setdefault(user_id, []).extend(names)
                snapshot.entitlements.extend(role_catalog)
                snapshot.directory_roles = assigned_roles

            groups = changed_groups
            _assemble_snapshot(snapshot, changed_users, groups, membership, app_roles_per_user)
            fetched = len(changed_users) + len(changed_groups)
            snapshot.delta = {
                "used_delta": used_users_delta,
                "full": not used_users_delta,
                "records_fetched": fetched,
                "removed_ids": removed_users,
                "current_ids": None,
                "users_delta_link": new_users_link,
                "groups_delta_link": new_groups_link,
                "watermark": None,
                "cookie": None,
                "mechanism": "graph_delta",
            }
    except EntraConnectorError:
        raise
    except httpx.HTTPError as exc:
        raise EntraConnectorError(
            f"Could not reach Microsoft Graph ({exc.__class__.__name__})"
        ) from exc
    return snapshot


async def _paged_with_refresh(
    client: httpx.AsyncClient,
    parsed: EntraConfig,
    secret: str | None,
    url: str,
    params: dict[str, Any],
    counter: dict[str, int],
) -> list[dict[str, Any]]:
    """Page through a collection, refreshing the token once if Graph rejects it."""
    token = await fetch_token(parsed, secret, client)
    try:
        return await _paged(client, token, url, params=params, counter=counter)
    except EntraConnectorError as exc:
        if "401" not in str(exc):
            raise
        token = await fetch_token(parsed, secret, client, force=True)
        counter["pages"] = 0
        return await _paged(client, token, url, params=params, counter=counter)


def _assemble_snapshot(
    snapshot: EntraSnapshot,
    users: list[dict[str, Any]],
    groups: list[dict[str, Any]],
    membership: dict[str, list[str]],
    app_roles_per_user: dict[str, list[str]],
) -> None:
    """Turn raw Graph rows into MappedRecords and the entitlement catalog."""
    for user in users:
        record = _build_user_record(user)
        if record is None:
            snapshot.entries_skipped += 1
        else:
            snapshot.accounts.append(record)
    for group in groups:
        name = _text(group.get("displayName")) or _text(group.get("id")) or "group"
        member_count = sum(1 for names in membership.values() if name in names)
        snapshot.entitlements.append(_group_entitlement(group, member_count))
    role_names = {
        entry["name"]
        for entry in snapshot.entitlements
        if entry.get("entitlement_type") == DIRECTORY_ROLE_TYPE
    }
    for record in snapshot.accounts:
        record.entitlements.extend(membership.get(record.native_id, []))
        for name in app_roles_per_user.get(record.native_id, []):
            record.entitlements.append(name)
            record.entitlement_types[name] = (
                DIRECTORY_ROLE_TYPE if name in role_names else APP_ROLE_TYPE
            )
        # ``memberOf`` returns directory roles alongside groups, and an app-role or
        # directory-role displayName can equal a group name. Entitlements are keyed by name
        # and the junction table has a UNIQUE(account_id, entitlement_id) constraint, so a
        # repeated name adds nothing — drop duplicates while preserving first-seen order.
        record.entitlements = list(dict.fromkeys(record.entitlements))


async def validate(
    config: dict[str, Any] | EntraConfig,
    secret: str | None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Fetch a token only: a bad tenant, client id or secret fails here, cheaply and safely."""
    parsed = config if isinstance(config, EntraConfig) else EntraConfig.model_validate(config)
    assert_outbound_allowed(parsed)
    try:
        async with _client(transport) as client:
            await fetch_token(parsed, secret, client, force=True)
    except EntraConnectorError:
        raise
    except httpx.HTTPError as exc:
        raise EntraConnectorError(
            f"Could not reach the Entra authority ({exc.__class__.__name__})"
        ) from exc
    return {
        "ok": True,
        "message": "Token acquired with the client credentials",
        "tenant_id": parsed.tenant_id,
        "client_id": parsed.client_id,
        "authority": parsed.resolved_authority,
        "graph_base": parsed.graph_base,
        "warnings": [],
    }


__all__ = [
    "APP_ROLE_TYPE",
    "DIRECTORY_ROLE_TYPE",
    "EntraConfig",
    "EntraConnectorError",
    "EntraResyncRequired",
    "EntraSnapshot",
    "GRAPH_SCOPE",
    "clear_token_cache",
    "fetch",
    "fetch_token",
    "validate",
]
