"""Google Workspace connector: Directory API (read-only) with service-account auth.

- Auth lives in ``google_auth``: an RS256 JWT assertion (``pyjwt``) with ``iss`` = client email,
  ``scope`` = the fixed read-only directory scopes, ``aud`` = token endpoint, ``sub`` =
  ``subject_email`` (domain-wide delegation) is exchanged for a cached access token that is
  refreshed before it expires (and exactly once on a 401).
- Directory API: ``users`` (``nextPageToken``), ``groups`` + each group's ``members``, and
  optional ``roles`` / ``roleAssignments``.
- Groups become ``google:group:<email>`` and roles ``google:role:<name>`` entitlements.
  **Privileged** = ``isAdmin`` or ``isDelegatedAdmin`` or an assigned privileged role (the
  super-admin role is built in); the list extends through the ``is_privileged`` override and a
  sync never lowers that flag.

The SSRF guard gates the token and directory URLs; the service-account key is a write-only
secret (``DataSource.connector_secret``) that never reaches a response or a log.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.core.net import OutboundURLBlocked, assert_outbound_url
from app.schemas.source import GoogleWorkspaceConfig
from app.services.connectors import http_common
from app.services.connectors.delimited_file import MappedRecord
from app.services.connectors.google_auth import (
    UNREACHABLE,
    GoogleWorkspaceConnectorError,
    fetch_token,
)
from app.services.connectors.google_mapping import (
    GROUP_TYPE,
    apply_member_counts,
    apply_role_privilege,
    attach_roles,
    build_user_record,
    group_entitlement,
    public_record,
    role_entitlement,
)

MAX_PAGES = 5000
PREVIEW_ROWS = 10

_text = http_common.text


@dataclass
class GoogleSnapshot:
    """Result of one Directory fetch."""

    accounts: list[MappedRecord] = field(default_factory=list)
    entitlements: list[dict[str, Any]] = field(default_factory=list)
    entries_skipped: int = 0
    pages: int = 0
    suspended: int = 0
    archived: int = 0
    super_admins: int = 0
    delegated_admins: int = 0
    privileged_accounts: int = 0
    roles: int = 0
    groups: int = 0


# Tests (and only tests) inject a mock transport here; production always uses the network.
TRANSPORT_OVERRIDE: httpx.AsyncBaseTransport | None = None

_TOKENS = http_common.TokenCache()


def clear_token_cache() -> None:
    """Drop cached access tokens (tests, or after a configuration change)."""
    _TOKENS.clear()


def _client(transport: httpx.AsyncBaseTransport | None) -> httpx.AsyncClient:
    return http_common.new_client(transport or TRANSPORT_OVERRIDE)


def assert_outbound_allowed(config: GoogleWorkspaceConfig) -> None:
    """Refuse to send the service-account assertion to a private/non-HTTP endpoint."""
    assert_outbound_url(config.token_url, field="token_url")
    assert_outbound_url(config.directory_base, field="directory_base")


# --------------------------------------------------------------------------------------
# Directory API
# --------------------------------------------------------------------------------------


def google_error(
    response: httpx.Response, url: str, token: str | None
) -> GoogleWorkspaceConnectorError:
    """Translate a Directory API error using its ``error.message`` (token redacted)."""
    detail = http_common.redact(http_common.http_detail(response), token)[:300]
    suffix = f": {detail}" if detail else ""
    status = response.status_code
    if status in (401, 403):
        return GoogleWorkspaceConnectorError(
            f"Google Directory rejected the request (HTTP {status}) from {url}{suffix}"
        )
    if status == 404:
        return GoogleWorkspaceConnectorError(
            f"Google Directory resource not found at {url}{suffix}"
        )
    if status == 429:
        return GoogleWorkspaceConnectorError(
            f"Google Directory is throttling requests (HTTP 429){suffix}"
        )
    return GoogleWorkspaceConnectorError(
        f"Google Directory request failed (HTTP {status}) from {url}{suffix}"
    )


# --------------------------------------------------------------------------------------
# Public API: validate / fetch
# --------------------------------------------------------------------------------------


def _directory_url(config: GoogleWorkspaceConfig, path: str) -> str:
    return f"{config.directory_base.rstrip('/')}/{path.lstrip('/')}"


def _user_query(config: GoogleWorkspaceConfig, *, preview: bool = False) -> dict[str, Any]:
    query: dict[str, Any] = {
        "customer": config.customer_id,
        "maxResults": min(config.page_size, PREVIEW_ROWS) if preview else config.page_size,
        "projection": "full",
        "orderBy": "email",
    }
    if config.domain:
        query["domain"] = config.domain
    return query


@dataclass
class _Directory:
    """One authorised Directory session: paged lists, one token refresh on a rejected token."""

    client: httpx.AsyncClient
    config: GoogleWorkspaceConfig
    secret: str | None
    token: str
    pages: int = 0

    def group_params(self) -> dict[str, Any]:
        return (
            {"domain": self.config.domain}
            if self.config.domain
            else {"customer": self.config.customer_id}
        )

    async def _get(self, url: str, params: dict[str, Any] | None) -> Any:
        """One authorised Directory GET (SSRF-guarded, size-capped, JSON)."""
        assert_outbound_url(url, field="url")
        try:
            response = await self.client.get(
                url, params=params, headers={"Authorization": f"Bearer {self.token}"}
            )
        except httpx.TimeoutException as exc:
            raise GoogleWorkspaceConnectorError(
                f"Google Directory timed out after {self.config.timeout_seconds:g}s"
            ) from exc
        except httpx.HTTPError as exc:
            raise GoogleWorkspaceConnectorError(
                f"{UNREACHABLE} ({exc.__class__.__name__})"
            ) from exc
        try:
            http_common.check_response_size(response)
        except ValueError as exc:
            raise GoogleWorkspaceConnectorError(str(exc)) from exc
        if response.status_code >= 400:
            raise google_error(response, url, self.token)
        try:
            return response.json() if response.content else {}
        except ValueError as exc:
            raise GoogleWorkspaceConnectorError(
                f"Google Directory returned a non-JSON response from {url}"
            ) from exc

    async def _paged(
        self, url: str, params: dict[str, Any] | None, item_key: str, max_pages: int = MAX_PAGES
    ) -> tuple[list[dict[str, Any]], int]:
        """Follow ``nextPageToken``; returns ``(items, pages)``. Stops on an empty page."""
        collected: list[dict[str, Any]] = []
        page_token: str | None = None
        pages = 0
        while pages < min(max_pages, MAX_PAGES):
            query = {**(params or {}), **({"pageToken": page_token} if page_token else {})}
            payload = await self._get(url, query)
            pages += 1
            items = [
                item for item in ((payload or {}).get(item_key) or []) if isinstance(item, dict)
            ]
            collected.extend(items)
            page_token = _text((payload or {}).get("nextPageToken"))
            if not page_token or not items:
                break
        return collected, pages

    async def list(
        self, path: str, params: dict[str, Any] | None, *, item_key: str, max_pages: int = MAX_PAGES
    ) -> list[dict[str, Any]]:
        """A paged Directory list; a rejected token is refreshed once and the call retried.

        ``max_pages=1`` gives a single-page preview (test connection) without following
        ``nextPageToken`` into the whole directory.
        """
        url = _directory_url(self.config, path)
        try:
            items, pages = await self._paged(url, params, item_key, max_pages)
        except GoogleWorkspaceConnectorError as exc:
            if "(HTTP 401)" not in str(exc):
                raise
            self.token = await fetch_token(self.config, self.secret, self.client, force=True)
            items, pages = await self._paged(url, params, item_key, max_pages)
        self.pages += pages
        return items

    async def roles(self) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
        """``(roles, assignments by user id)`` — both lists come from the customer."""
        roles = await self.list("roles", {"customer": self.config.customer_id}, item_key="items")
        by_user: dict[str, list[dict[str, Any]]] = {}
        assignments = await self.list(
            "roleAssignments", {"customer": self.config.customer_id}, item_key="items"
        )
        for assignment in assignments:
            user_id = _text(assignment.get("assignedToUserId"))
            if user_id:
                by_user.setdefault(user_id, []).append(assignment)
        return roles, by_user

    async def membership(self, groups: list[dict[str, Any]]) -> dict[str, list[str]]:
        """``{member email (lower): [group email]}`` from each group's ``members``."""
        membership: dict[str, list[str]] = {}
        for group in groups:
            group_id, email = _text(group.get("id")), _text(group.get("email"))
            if not (group_id and email):
                continue
            members = await self.list(
                f"groups/{group_id}/members",
                {"maxResults": self.config.page_size},
                item_key="members",
            )
            for member in members:
                member_email = _text(member.get("email"))
                if member_email and member.get("type") in (None, "USER", "GROUP"):
                    membership.setdefault(member_email.lower(), []).append(email)
        return membership


def _parsed(config: dict[str, Any] | GoogleWorkspaceConfig) -> GoogleWorkspaceConfig:
    return (
        config
        if isinstance(config, GoogleWorkspaceConfig)
        else GoogleWorkspaceConfig.model_validate(config)
    )


def _step(name: str, message: str, count: int) -> dict[str, Any]:
    return {"step": name, "ok": True, "message": message, "count": count}


async def validate(
    config: dict[str, Any] | GoogleWorkspaceConfig,
    secret: str | None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Test the connection with step results: token -> users page 1 -> groups page 1 -> roles."""
    parsed = _parsed(config)
    assert_outbound_allowed(parsed)
    started = time.monotonic()
    steps: list[dict[str, Any]] = []
    try:
        async with _client(transport) as client:
            token = await fetch_token(parsed, secret, client, force=True)
            steps.append(_step("token", "Service-account token acquired", 1))
            api = _Directory(client, parsed, secret, token)
            users = await api.list(
                "users", _user_query(parsed, preview=True), item_key="users", max_pages=1
            )
            steps.append(_step("users", f"Users page 1 returned {len(users)} user(s)", len(users)))
            groups = await api.list(
                "groups",
                {**api.group_params(), "maxResults": PREVIEW_ROWS},
                item_key="groups",
                max_pages=1,
            )
            steps.append(
                _step("groups", f"Groups page 1 returned {len(groups)} group(s)", len(groups))
            )
            role_count = 0
            if parsed.fetch_roles:
                roles, _ = await api.roles()
                role_count = len(roles)
                steps.append(_step("roles", f"{role_count} admin role(s)", role_count))
    except GoogleWorkspaceConnectorError:
        raise
    except OutboundURLBlocked:
        raise
    except httpx.HTTPError as exc:
        raise GoogleWorkspaceConnectorError(f"{UNREACHABLE} ({exc.__class__.__name__})") from exc
    latency_ms = int((time.monotonic() - started) * 1000)
    records = [
        build_user_record(user, include_suspended=True, include_archived=True)[0] for user in users
    ]
    return {
        "ok": True,
        "message": (
            f"Connected: {len(users)} user(s) on page 1, {len(groups)} group(s), "
            f"{role_count} role(s) ({latency_ms} ms)"
        ),
        "steps": steps,
        "sample_count": len(records),
        "records": [public_record(record) for record in records],
        "groups": len(groups),
        "roles": role_count,
        "subject_email": parsed.subject_email,
        "domain": parsed.domain,
        "latency_ms": latency_ms,
        "warnings": [],
    }


async def fetch(
    config: dict[str, Any] | GoogleWorkspaceConfig,
    secret: str | None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> GoogleSnapshot:
    """Fetch users, groups (+ members) and roles (+ assignments) from the Directory API."""
    parsed = _parsed(config)
    assert_outbound_allowed(parsed)
    snapshot = GoogleSnapshot()
    try:
        async with _client(transport) as client:
            api = _Directory(client, parsed, secret, await fetch_token(parsed, secret, client))
            users = await api.list("users", _user_query(parsed), item_key="users")
            groups = await api.list(
                "groups", {**api.group_params(), "maxResults": parsed.page_size}, item_key="groups"
            )
            membership = await api.membership(groups)
            roles: list[dict[str, Any]] = []
            assignments: dict[str, list[dict[str, Any]]] = {}
            if parsed.fetch_roles:
                roles, assignments = await api.roles()
            snapshot.pages = api.pages
            snapshot.groups = len(groups)
            snapshot.roles = len(roles)
            snapshot.entitlements = [
                entry
                for entry in (
                    *(group_entitlement(group, parsed.entitlement_prefix) for group in groups),
                    *(role_entitlement(role, parsed.entitlement_prefix) for role in roles),
                )
                if entry is not None
            ]
            role_by_id = {_text(role.get("roleId")): role for role in roles}
            for user in users:
                record, flags = build_user_record(
                    user,
                    include_suspended=parsed.include_suspended,
                    include_archived=parsed.include_archived,
                )
                snapshot.suspended += int(bool(flags.get("suspended")))
                snapshot.archived += int(bool(flags.get("archived")))
                if record is None:
                    snapshot.entries_skipped += 1
                    continue
                snapshot.super_admins += int(bool(flags.get("super_admin")))
                snapshot.delegated_admins += int(bool(flags.get("delegated_admin")))
                privileged_role = attach_roles(
                    record,
                    assignments.get(record.native_id, []),
                    role_by_id,
                    parsed.entitlement_prefix,
                )
                for email in membership.get((record.email or "").lower(), []):
                    qualified = f"{parsed.entitlement_prefix}group:{email}"
                    record.entitlements.append(qualified)
                    record.entitlement_types[qualified] = GROUP_TYPE
                if apply_role_privilege(record, privileged_role):
                    snapshot.privileged_accounts += 1
                snapshot.accounts.append(record)
    except GoogleWorkspaceConnectorError:
        raise
    except OutboundURLBlocked:
        raise
    except httpx.HTTPError as exc:
        raise GoogleWorkspaceConnectorError(f"{UNREACHABLE} ({exc.__class__.__name__})") from exc
    apply_member_counts(snapshot.accounts, snapshot.entitlements)
    return snapshot
