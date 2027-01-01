"""Entra connector tests with a mocked HTTP transport (no live tenant, no network)."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

import app.services.connectors.entra as entra_module
from app.schemas.source import EntraConfig
from app.services.connectors import ConnectorError, fetch_snapshot
from app.services.connectors import test_connection as connector_test_connection
from app.services.connectors.entra import (
    EntraConnectorError,
    clear_token_cache,
    fetch,
    validate,
)

AUTHORITY = "https://login.microsoftonline.com/tenant-1/v2.0"
OAUTH2_BASE = "https://login.microsoftonline.com/tenant-1"
GRAPH = "https://graph.microsoft.com/v1.0"
TENANT = "tenant-1"
CLIENT = "client-1"
SECRET = "super-secret-value"

CONFIG: dict[str, Any] = {
    "tenant_id": TENANT,
    "client_id": CLIENT,
    "domain": "contoso.onmicrosoft.com",
    "graph_base": GRAPH,
    "authority": AUTHORITY,
    "page_size": 2,
}


def user(uid: str, upn: str, **extra: Any) -> dict[str, Any]:
    return {
        "id": uid,
        "userPrincipalName": upn,
        "mail": upn,
        "displayName": upn.split("@")[0].title(),
        "givenName": upn.split("@")[0].title(),
        "surname": "Doe",
        "jobTitle": "Engineer",
        "department": "Engineering",
        "officeLocation": "Berlin",
        "accountEnabled": True,
        **extra,
    }


USERS = [
    user("u1", "alice@contoso.example"),
    user("u2", "bob@contoso.example"),
    user("u3", "cara@contoso.example", accountEnabled=False),
]
GROUPS = [
    {
        "id": "g1",
        "displayName": "Admins",
        "description": "Administrators",
        "groupTypes": ["Security"],
        "mailEnabled": False,
        "securityEnabled": True,
        "mailNickname": "admins",
    },
    {
        "id": "g2",
        "displayName": "Developers",
        "description": None,
        "groupTypes": ["Unified"],
        "mailEnabled": True,
        "securityEnabled": False,
        "mailNickname": "developers",
    },
]


class Recorder:
    """Records every request so tests can assert on paging, headers and retries."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return route(request)

    def urls(self) -> list[str]:
        return [str(request.url) for request in self.requests]


DIRECTORY_ROLES: dict[str, list[dict[str, Any]]] = {
    "u1": [
        {
            "id": "dir-role-1",
            "displayName": "User Administrator",
            "description": "Can manage users and groups.",
            "roleTemplateId": "fe930be7-5e62-47db-91af-98c3a49a38b1",
        }
    ],
    "u2": [],
    "u3": [
        {
            "id": "dir-role-2",
            "displayName": "Global Reader",
            "description": None,
            "roleTemplateId": "f2ef992c-3afb-46b9-b7cf-a126ee74c451",
        }
    ],
}


def route(request: httpx.Request) -> httpx.Response:
    """Stateless fake Graph: page 1 of a collection advertises a nextLink, page 2 does not."""
    url = str(request.url)
    if url.endswith("/oauth2/v2.0/token"):
        return httpx.Response(200, json={"access_token": "token-1", "expires_in": 3600})
    if "microsoft.graph.directoryRole" in url:
        user_id = url.split("/users/", 1)[1].split("/", 1)[0]
        return httpx.Response(200, json={"value": DIRECTORY_ROLES.get(user_id, [])})
    if "/appRoleAssignments" in url:
        return httpx.Response(
            200,
            json={
                "value": [
                    {
                        "appRoleId": "role-1",
                        "resourceId": "sp-1",
                        "resourceDisplayName": "Contoso HR",
                    }
                ]
            },
        )
    if "/memberOf" in url:
        return httpx.Response(200, json={"value": [{"id": "g1", "displayName": "Admins"}]})
    if "/members" in url:
        return httpx.Response(200, json={"value": [{"id": "u1"}, {"id": "u2"}]})
    if "/users" in url:
        if "skiptoken" in url:
            return httpx.Response(200, json={"value": USERS[2:]})
        return httpx.Response(
            200,
            json={"value": USERS[:2], "@odata.nextLink": f"{GRAPH}/users?$skiptoken=page2"},
        )
    if "/groups" in url:
        return httpx.Response(200, json={"value": GROUPS})
    if "/servicePrincipals/" in url:
        return httpx.Response(
            200,
            json={
                "id": "sp-1",
                "displayName": "Contoso HR",
                "appRoles": [
                    {
                        "id": "role-1",
                        "displayName": "HR Reader",
                        "value": "Reader",
                        "description": "Read HR data",
                    }
                ],
            },
        )
    return httpx.Response(404, json={"error": {"message": "not found"}})


def transport(recorder: Recorder | None = None) -> httpx.MockTransport:
    handler = recorder.handler if recorder else route
    return httpx.MockTransport(handler)


@pytest.fixture(autouse=True)
def _clean_cache():
    clear_token_cache()
    yield
    clear_token_cache()


def test_config_resolves_endpoints_from_the_tenant() -> None:
    config = EntraConfig.model_validate({"tenant_id": "tid", "client_id": "cid"})
    assert config.resolved_authority == "https://login.microsoftonline.com/tid/v2.0"
    assert config.token_url().endswith("/tid/oauth2/v2.0/token")
    assert config.jwks_url().endswith("/tid/discovery/v2.0/keys")
    assert config.group_filter() is None


def test_config_builds_a_group_type_filter() -> None:
    config = EntraConfig.model_validate(
        {"tenant_id": "t", "client_id": "c", "group_types": ["Security", "Unified"]}
    )
    assert config.group_filter() == (
        "groupTypes/any(x:x eq 'Security') or groupTypes/any(x:x eq 'Unified')"
    )


@pytest.mark.parametrize(
    "payload",
    [
        {"tenant_id": "", "client_id": "c"},
        {"tenant_id": "t", "client_id": "c", "graph_base": "ftp://x"},
        {"tenant_id": "t", "client_id": "c", "user_select": "displayName"},
        {"tenant_id": "t", "client_id": "c", "page_size": 0},
    ],
)
def test_config_rejects_invalid_values(payload: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        EntraConfig.model_validate(payload)


async def test_token_success_and_cache() -> None:
    recorder = Recorder()
    config = EntraConfig.model_validate(CONFIG)
    async with httpx.AsyncClient(transport=transport(recorder)) as client:
        first = await entra_module.fetch_token(config, SECRET, client, force=True)
        second = await entra_module.fetch_token(config, SECRET, client)
    assert first == second == "token-1"
    token_requests = [url for url in recorder.urls() if url.endswith("/oauth2/v2.0/token")]
    assert len(token_requests) == 1, "second call must reuse the cached token"
    body = recorder.requests[0].read().decode()
    assert "grant_type=client_credentials" in body
    assert f"client_id={CLIENT}" in body
    assert "scope=https%3A%2F%2Fgraph.microsoft.com%2F.default" in body


async def test_token_invalid_client_maps_to_a_clear_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={
                "error": "invalid_client",
                "error_description": "AADSTS7000215: Invalid client secret provided.",
            },
        )

    config = EntraConfig.model_validate(CONFIG)
    with pytest.raises(EntraConnectorError, match="client id and client secret"):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await entra_module.fetch_token(config, SECRET, client, force=True)


@pytest.mark.parametrize(
    ("error", "description", "expected"),
    [
        ("invalid_client", "AADSTS7000215: Invalid client secret", "client id and client secret"),
        ("invalid_request", "AADSTS90002: Tenant not found", "tenant id"),
        ("unauthorized_client", "AADSTS700016: Application not found", "client id"),
        ("invalid_scope", "AADSTS70011: scope invalid", "User.Read.All"),
    ],
)
async def test_token_error_mapping(error: str, description: str, expected: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": error, "error_description": description})

    config = EntraConfig.model_validate(CONFIG)
    with pytest.raises(EntraConnectorError, match=expected):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await entra_module.fetch_token(config, SECRET, client, force=True)


async def test_token_missing_secret_is_rejected_before_any_request() -> None:
    config = EntraConfig.model_validate(CONFIG)
    with pytest.raises(EntraConnectorError, match="client secret is required"):
        async with httpx.AsyncClient(transport=transport()) as client:
            await entra_module.fetch_token(config, "   ", client, force=True)


async def test_fetch_follows_next_link_and_maps_users() -> None:
    clear_token_cache()
    recorder = Recorder()

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/users" in url and "appRoleAssignments" not in url and "/memberOf" not in url:
            recorder.requests.append(request)
            if "skiptoken" not in url:
                return httpx.Response(
                    200,
                    json={
                        "value": USERS[:2],
                        "@odata.nextLink": f"{GRAPH}/users?$skiptoken=page2",
                    },
                )
            return httpx.Response(200, json={"value": USERS[2:]})
        return route(request)

    snapshot = await fetch(CONFIG, SECRET, transport=httpx.MockTransport(handler))
    assert len(snapshot.accounts) == 3
    # 2 user pages + 1 group page
    assert snapshot.pages == 3
    alice = next(record for record in snapshot.accounts if record.native_id == "u1")
    assert alice.account_name == "alice@contoso.example"
    assert alice.email == "alice@contoso.example"
    assert alice.first_name == "Alice"
    assert alice.title == "Engineer"
    assert alice.location == "Berlin"
    assert alice.attributes["is_active"] is True
    cara = next(record for record in snapshot.accounts if record.native_id == "u3")
    assert cara.attributes["is_active"] is False
    first_users_page = next(url for url in recorder.urls() if "/users?" in url)
    assert "%24select=" in first_users_page or "$select=" in first_users_page


async def test_fetch_collects_groups_and_memberships() -> None:
    snapshot = await fetch(CONFIG, SECRET, transport=transport())
    group_names = {
        entry["name"] for entry in snapshot.entitlements if entry["entitlement_type"] == "group"
    }
    assert group_names == {"Admins", "Developers"}
    admins = next(entry for entry in snapshot.entitlements if entry["name"] == "Admins")
    assert admins["attributes"]["group_id"] == "g1"
    assert admins["attributes"]["security_enabled"] is True
    assert admins["member_count"] == 2
    alice = next(record for record in snapshot.accounts if record.native_id == "u1")
    assert "Admins" in alice.entitlements
    assert alice.entitlement_types.get("Admins") != "app_role"


async def test_fetch_uses_user_member_of_when_groups_outnumber_users() -> None:
    """With 1 user and 2 groups, per-user memberOf is cheaper (1 request) than per-group (2)."""
    clear_token_cache()

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/users" in url and "appRoleAssignments" not in url and "/memberOf" not in url:
            return httpx.Response(200, json={"value": USERS[:1]})
        if "/memberOf" in url:
            return httpx.Response(
                200,
                json={
                    "value": [
                        {"id": "g1", "displayName": "Admins"},
                        {"id": "g2", "displayName": "Developers"},
                    ]
                },
            )
        return route(request)

    snapshot = await fetch(
        {**CONFIG, "include_app_roles": False}, SECRET, transport=httpx.MockTransport(handler)
    )
    assert snapshot.membership_mode == "user_member_of"
    assert snapshot.membership_requests == 1
    alice = snapshot.accounts[0]
    assert alice.entitlements == ["Admins", "Developers"]


async def test_fetch_collects_app_roles_as_entitlements() -> None:
    snapshot = await fetch(CONFIG, SECRET, transport=transport())
    app_roles = [
        entry for entry in snapshot.entitlements if entry["entitlement_type"] == "app_role"
    ]
    assert [entry["name"] for entry in app_roles] == ["HR Reader"]
    assert app_roles[0]["attributes"]["resource_display_name"] == "Contoso HR"
    # every one of the 3 users carries one assignment
    assert snapshot.app_roles == 3
    alice = next(record for record in snapshot.accounts if record.native_id == "u1")
    assert "HR Reader" in alice.entitlements
    assert alice.entitlement_types["HR Reader"] == "app_role"


async def test_fetch_retries_429_once_and_honours_retry_after(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_token_cache()
    calls: list[str] = []
    slept: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        slept.append(seconds)

    monkeypatch.setattr(entra_module.asyncio, "sleep", fake_sleep)

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/oauth2/v2.0/token"):
            return httpx.Response(200, json={"access_token": "token-1", "expires_in": 3600})
        if "/users" in url and not any(
            part in url for part in ("appRoleAssignments", "/memberOf", "directoryRole")
        ):
            calls.append(url)
            if len(calls) == 1:
                return httpx.Response(429, headers={"Retry-After": "2"}, json={"error": {}})
            return httpx.Response(200, json={"value": USERS[:1]})
        if "/groups" in url:
            return httpx.Response(200, json={"value": []})
        if "/appRoleAssignments" in url:
            return httpx.Response(200, json={"value": []})
        return httpx.Response(200, json={"value": []})

    snapshot = await fetch(
        {**CONFIG, "include_groups": False}, SECRET, transport=httpx.MockTransport(handler)
    )
    assert slept == [2.0]
    assert len(calls) == 2
    assert len(snapshot.accounts) == 1


async def test_fetch_does_not_retry_more_than_once(monkeypatch: pytest.MonkeyPatch) -> None:
    clear_token_cache()

    async def fake_sleep(seconds: float) -> None:
        return None

    monkeypatch.setattr(entra_module.asyncio, "sleep", fake_sleep)
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/oauth2/v2.0/token"):
            return httpx.Response(200, json={"access_token": "token-1", "expires_in": 3600})
        calls["count"] += 1
        return httpx.Response(
            429, headers={"Retry-After": "0"}, json={"error": {"message": "throttled"}}
        )

    with pytest.raises(EntraConnectorError, match="throttling"):
        await fetch(
            {**CONFIG, "include_groups": False}, SECRET, transport=httpx.MockTransport(handler)
        )
    assert calls["count"] == 2, "exactly one retry"


async def test_fetch_maps_graph_403_to_consent_guidance() -> None:
    clear_token_cache()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/oauth2/v2.0/token"):
            return httpx.Response(200, json={"access_token": "token-1", "expires_in": 3600})
        return httpx.Response(403, json={"error": {"message": "Insufficient privileges"}})

    with pytest.raises(EntraConnectorError, match="admin consent"):
        await fetch(CONFIG, SECRET, transport=httpx.MockTransport(handler))


async def test_validate_fetches_only_a_token() -> None:
    recorder = Recorder()
    result = await validate(CONFIG, SECRET, transport=transport(recorder))
    assert result["ok"] is True
    assert result["tenant_id"] == TENANT
    assert recorder.urls() == [f"{OAUTH2_BASE}/oauth2/v2.0/token"]


async def test_validate_maps_invalid_credentials() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400, json={"error": "invalid_client", "error_description": "AADSTS7000222"}
        )

    with pytest.raises(EntraConnectorError, match="client id and client secret"):
        await validate(CONFIG, "wrong-secret", transport=httpx.MockTransport(handler))


async def test_validate_reports_transport_errors_without_leaking() -> None:
    config = EntraConfig.model_validate(CONFIG)

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    with pytest.raises(EntraConnectorError, match="Could not reach"):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await entra_module.fetch_token(config, SECRET, client, force=True)


async def test_registry_dispatches_entra(monkeypatch: pytest.MonkeyPatch) -> None:
    """The registry wires validate/fetch to the Entra connector."""
    import app.services.connectors as registry

    registry.validate_config("entra", CONFIG)
    entra_module.TRANSPORT_OVERRIDE = transport()
    try:
        payload = await fetch_snapshot("entra", CONFIG, SECRET)
    finally:
        entra_module.TRANSPORT_OVERRIDE = None
    assert len(payload["accounts"]) == 3
    assert payload["membership_mode"] == "group_members"

    async def failing(config: dict[str, Any], secret: str | None) -> dict[str, Any]:
        raise EntraConnectorError("bad")

    monkeypatch.setattr(registry, "entra_validate", failing)
    with pytest.raises(ConnectorError, match="bad"):
        await connector_test_connection("entra", CONFIG, SECRET)


def test_config_secret_never_appears_in_errors_or_snapshots() -> None:
    """The client secret is write-only: no snapshot field may carry it."""
    snapshot = entra_module.EntraSnapshot()
    assert not hasattr(snapshot, "secret")


def test_assemble_snapshot_dedupes_duplicate_entitlement_names() -> None:
    """``memberOf`` returns directory roles alongside groups, so a group and a role can share
    a displayName; the account must get one entitlement, not two (junction is UNIQUE)."""
    snapshot = entra_module.EntraSnapshot()
    entra_module._assemble_snapshot(
        snapshot,
        users=[user("u1", "alice@contoso.example")],
        groups=[
            {
                "id": "g1",
                "displayName": "Admins",
                "groupTypes": [],
                "mailEnabled": False,
                "securityEnabled": True,
                "mailNickname": "admins",
            }
        ],
        membership={"u1": ["Admins", "Admins"]},
        app_roles_per_user={},
    )
    assert snapshot.accounts[0].entitlements == ["Admins"]


def test_assemble_snapshot_dedupes_group_and_app_role_name_clash() -> None:
    """An app-role displayName that equals a group name collapses to one entitlement."""
    snapshot = entra_module.EntraSnapshot()
    entra_module._assemble_snapshot(
        snapshot,
        users=[user("u1", "alice@contoso.example")],
        groups=[
            {
                "id": "g1",
                "displayName": "Admins",
                "groupTypes": [],
                "mailEnabled": False,
                "securityEnabled": True,
                "mailNickname": "admins",
            }
        ],
        membership={"u1": ["Admins"]},
        app_roles_per_user={"u1": ["Admins"]},
    )
    alice = snapshot.accounts[0]
    assert alice.entitlements == ["Admins"]
    assert alice.entitlement_types["Admins"] == "app_role"


async def test_snapshot_accounts_have_no_secret_material() -> None:
    snapshot = await fetch(CONFIG, SECRET, transport=transport())
    blob = json.dumps(
        {
            "accounts": [record.__dict__ for record in snapshot.accounts],
            "entitlements": snapshot.entitlements,
        },
        default=str,
    )
    assert SECRET not in blob
    assert "token-1" not in blob


async def test_private_authority_is_refused_before_any_request() -> None:
    """The SSRF guard runs before the token request, so no secret ever leaves for a bad host."""
    from app.core.net import OutboundURLBlocked

    config = dict(CONFIG)
    config["authority"] = "http://169.254.169.254/latest/meta-data"
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"access_token": "should-not-happen"})

    with pytest.raises(OutboundURLBlocked):
        await fetch(config, SECRET, transport=httpx.MockTransport(record))
    assert seen == []


async def test_private_graph_base_is_refused_before_any_request() -> None:
    """The Graph base is guarded too, so an access token is never sent to an internal host."""
    from app.core.net import OutboundURLBlocked

    config = dict(CONFIG)
    config["graph_base"] = "http://127.0.0.1:8080/v1.0"
    with pytest.raises(OutboundURLBlocked):
        await fetch(config, SECRET)


async def test_connector_test_connection_reports_a_blocked_target_as_config_error(
    monkeypatch,
) -> None:
    """A refused URL is a configuration error (HTTP 400), never an unhandled exception."""
    from app.core import net

    monkeypatch.setattr(net, "_resolve_all", lambda host: ("10.0.0.1",))
    with pytest.raises(ConnectorError, match="private or non-routable"):
        await connector_test_connection("entra", CONFIG, SECRET)


# ---------------------------------------------------------------------------------------------
# Directory roles (Phase F §5)
# ---------------------------------------------------------------------------------------------


def _role_urls(recorder: Recorder) -> list[str]:
    return [url for url in recorder.urls() if "microsoft.graph.directoryRole" in url]


@pytest.mark.asyncio
async def test_fetch_ingests_directory_roles() -> None:
    clear_token_cache()
    recorder = Recorder()
    snapshot = await fetch(
        {**CONFIG, "include_groups": False, "include_app_roles": False},
        SECRET,
        transport=httpx.MockTransport(recorder.handler),
    )
    # One request per user, honouring paging like the other steps.
    assert len(_role_urls(recorder)) == len(USERS)
    assert "%24select=id%2CdisplayName%2Cdescription%2CroleTemplateId" in _role_urls(recorder)[0]
    assert snapshot.directory_roles == 2
    roles = {
        entry["name"]: entry
        for entry in snapshot.entitlements
        if entry["entitlement_type"] == "role"
    }
    assert set(roles) == {"User Administrator", "Global Reader"}
    user_admin = roles["User Administrator"]
    assert user_admin["description"] == "Can manage users and groups."
    assert user_admin["attributes"] == {
        "role_template_id": "fe930be7-5e62-47db-91af-98c3a49a38b1",
        "assignment_type": "active",
        "catalog_key": "microsoft-entra-id/fe930be7-5e62-47db-91af-98c3a49a38b1",
    }
    assert roles["Global Reader"]["description"] is None  # Graph returned none
    by_native = {record.native_id: record for record in snapshot.accounts}
    assert by_native["u1"].entitlement_types["User Administrator"] == "role"
    assert "User Administrator" in by_native["u1"].entitlements
    assert by_native["u2"].entitlement_types == {}  # bob: no directory role
    assert by_native["u3"].entitlement_types["Global Reader"] == "role"


@pytest.mark.asyncio
async def test_fetch_directory_roles_disabled() -> None:
    clear_token_cache()
    recorder = Recorder()
    snapshot = await fetch(
        {
            **CONFIG,
            "include_groups": False,
            "include_app_roles": False,
            "include_directory_roles": False,
        },
        SECRET,
        transport=httpx.MockTransport(recorder.handler),
    )
    assert _role_urls(recorder) == []
    assert snapshot.directory_roles == 0
    assert all(entry["entitlement_type"] != "role" for entry in snapshot.entitlements)


@pytest.mark.asyncio
async def test_fetch_directory_roles_empty_and_malformed() -> None:
    clear_token_cache()

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/oauth2/v2.0/token"):
            return httpx.Response(200, json={"access_token": "token-1", "expires_in": 3600})
        if "microsoft.graph.directoryRole" in url:
            # Entries without a template id or a name are dropped, not failed.
            return httpx.Response(
                200,
                json={
                    "value": [
                        {"id": "x1", "displayName": "No template"},
                        {"id": "x2", "roleTemplateId": "t-2"},
                        {"id": "x3", "displayName": "Fine", "roleTemplateId": "t-3"},
                    ]
                },
            )
        if "/users" in url:
            return httpx.Response(200, json={"value": USERS[:1]})
        return httpx.Response(200, json={"value": []})

    snapshot = await fetch(
        {**CONFIG, "include_groups": False, "include_app_roles": False},
        SECRET,
        transport=httpx.MockTransport(handler),
    )
    assert snapshot.directory_roles == 1
    roles = [entry for entry in snapshot.entitlements if entry["entitlement_type"] == "role"]
    assert [entry["name"] for entry in roles] == ["Fine"]


@pytest.mark.asyncio
async def test_fetch_directory_roles_follows_paging() -> None:
    clear_token_cache()
    pages: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/oauth2/v2.0/token"):
            return httpx.Response(200, json={"access_token": "token-1", "expires_in": 3600})
        if "microsoft.graph.directoryRole" in url:
            pages.append(url)
            if "skiptoken" not in url:
                return httpx.Response(
                    200,
                    json={
                        "value": [
                            {
                                "id": "d1",
                                "displayName": "User Administrator",
                                "roleTemplateId": "fe930be7-5e62-47db-91af-98c3a49a38b1",
                            }
                        ],
                        "@odata.nextLink": url + "&$skiptoken=p2",
                    },
                )
            return httpx.Response(
                200,
                json={
                    "value": [
                        {
                            "id": "d2",
                            "displayName": "Global Reader",
                            "roleTemplateId": "f2ef992c-3afb-46b9-b7cf-a126ee74c451",
                        }
                    ]
                },
            )
        if "/users" in url:
            return httpx.Response(200, json={"value": USERS[:1]})
        return httpx.Response(200, json={"value": []})

    snapshot = await fetch(
        {**CONFIG, "include_groups": False, "include_app_roles": False},
        SECRET,
        transport=httpx.MockTransport(handler),
    )
    assert len(pages) == 2
    assert snapshot.directory_roles == 2
    record = snapshot.accounts[0]
    assert sorted(record.entitlements) == ["Global Reader", "User Administrator"]


@pytest.mark.asyncio
async def test_fetch_directory_roles_error_is_connector_error() -> None:
    clear_token_cache()

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/oauth2/v2.0/token"):
            return httpx.Response(200, json={"access_token": "token-1", "expires_in": 3600})
        if "microsoft.graph.directoryRole" in url:
            return httpx.Response(403, json={"error": {"message": "Insufficient privileges"}})
        if "/users" in url:
            return httpx.Response(200, json={"value": USERS[:1]})
        return httpx.Response(200, json={"value": []})

    with pytest.raises(EntraConnectorError, match="403"):
        await fetch(
            {**CONFIG, "include_groups": False, "include_app_roles": False},
            SECRET,
            transport=httpx.MockTransport(handler),
        )


def test_directory_roles_default_on_and_visible_in_schema() -> None:
    parsed = EntraConfig.model_validate(CONFIG)
    assert parsed.include_directory_roles is True
    assert "include_directory_roles" in EntraConfig.model_json_schema()["properties"]


async def test_fetch_requests_sign_in_activity_and_flattens_it() -> None:
    """The connector requests ``signInActivity`` and flattens ``lastSignInDateTime`` (Phase I)."""
    clear_token_cache()
    recorder = Recorder()
    signed_in = "2026-11-01T09:00:00Z"

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/users" in url and "appRoleAssignments" not in url and "/memberOf" not in url:
            recorder.requests.append(request)
            return httpx.Response(
                200,
                json={
                    "value": [
                        user(
                            "u1",
                            "alice@contoso.example",
                            signInActivity={"lastSignInDateTime": signed_in},
                        )
                    ]
                },
            )
        return route(request)

    snapshot = await fetch(CONFIG, SECRET, transport=httpx.MockTransport(handler))
    alice = next(record for record in snapshot.accounts if record.native_id == "u1")
    assert alice.attributes["lastSignInDateTime"] == signed_in
    users_url = next(url for url in recorder.urls() if "/users?" in url)
    assert "signInActivity" in users_url


async def test_fetch_skips_empty_sign_in_activity() -> None:
    """An empty ``signInActivity`` object stays *unknown* (no flat attribute)."""
    clear_token_cache()

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/users" in url and "appRoleAssignments" not in url and "/memberOf" not in url:
            return httpx.Response(
                200, json={"value": [user("u1", "alice@contoso.example", signInActivity={})]}
            )
        return route(request)

    snapshot = await fetch(CONFIG, SECRET, transport=httpx.MockTransport(handler))
    alice = next(record for record in snapshot.accounts if record.native_id == "u1")
    assert "lastSignInDateTime" not in alice.attributes
