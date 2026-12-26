"""Google Workspace connector tests: JWT assertion, Directory API, roles (mocked transport)."""

from __future__ import annotations

import json
import re
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from pydantic import ValidationError

import app.services.connectors.google_workspace as google_workspace
from app.core.net import OutboundURLBlocked
from app.schemas.source import GOOGLE_SCOPES, GoogleWorkspaceConfig
from app.services.connectors import ConnectorError, fetch_snapshot, validate_config
from app.services.connectors import test_connection as connector_test_connection
from app.services.connectors.google_auth import (
    GoogleWorkspaceConnectorError,
    clear_token_cache,
    parse_service_account,
)
from app.services.connectors.google_mapping import (
    build_user_record,
    group_entitlement,
    role_entitlement,
    role_is_privileged,
)
from app.services.connectors.google_workspace import fetch, validate

TOKEN_URL = "https://oauth2.googleapis.com/token"
DIRECTORY = "https://admin.googleapis.com/admin/directory/v1"
CLIENT_EMAIL = "sa@project.iam.gserviceaccount.com"
SUBJECT = "admin@example.com"


@pytest.fixture(scope="session")
def private_key_pem() -> str:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()


@pytest.fixture(scope="session")
def public_key(private_key_pem: str):
    return serialization.load_pem_private_key(private_key_pem.encode(), password=None).public_key()


@pytest.fixture(scope="session")
def service_account(private_key_pem: str) -> dict[str, Any]:
    return {
        "type": "service_account",
        "client_email": CLIENT_EMAIL,
        "private_key": private_key_pem,
        "token_uri": TOKEN_URL,
        "project_id": "project",
    }


def user(number: int, **overrides: Any) -> dict[str, Any]:
    record: dict[str, Any] = {
        "id": f"uid-{number}",
        "primaryEmail": f"user{number}@example.com",
        "name": {"fullName": f"User {number}", "givenName": "First", "familyName": "Last"},
        "suspended": False,
        "archived": False,
        "orgUnitPath": "/Corp/Engineering",
        "isAdmin": False,
        "isDelegatedAdmin": False,
        "lastLoginTime": "2024-06-01T10:00:00Z",
        "creationTime": "2023-01-01T00:00:00Z",
        "aliases": [f"alias{number}@example.com"],
    }
    record.update(overrides)
    return record


USERS = [
    user(1, isAdmin=True),
    user(2, suspended=True),
    user(
        3,
        isDelegatedAdmin=True,
        customSchemas={"HR": {"employeeType": "Staff", "costCenter": ["123"]}},
    ),
]
GROUPS = [{"id": "g1", "email": "eng@example.com", "name": "Engineering", "description": "Eng"}]
MEMBERS = [
    {"email": "user1@example.com", "type": "USER"},
    {"email": "user3@example.com", "type": "USER"},
]
ROLES = [
    {"roleId": "superadmin", "roleName": "_SUPER_ADMIN_ROLE_NAME", "isSuperAdminRole": True},
    {"roleId": "r2", "roleName": "Help Desk", "roleDescription": "Reset passwords"},
    {"roleId": "r3", "roleName": "Compliance", "isSuperAdminRole": False},
]
ASSIGNMENTS = [
    {"roleId": "superadmin", "assignedToUserId": "uid-1"},
    {"roleId": "r2", "assignedToUserId": "uid-3"},
]


def config(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {"subject_email": SUBJECT, "domain": "example.com"}
    base.update(overrides)
    return base


def directory_handler(
    requests: list[httpx.Request] | None = None,
    *,
    users: list[dict[str, Any]] | None = None,
    roles: list[dict[str, Any]] | None = None,
    assignments: list[dict[str, Any]] | None = None,
    token_status: int = 200,
    page_size: int = 2,
):
    users = USERS if users is None else users
    roles = ROLES if roles is None else roles
    assignments = ASSIGNMENTS if assignments is None else assignments

    def handle(request: httpx.Request) -> httpx.Response:
        if requests is not None:
            requests.append(request)
        path = request.url.path
        if str(request.url) == TOKEN_URL:
            if token_status != 200:
                return httpx.Response(
                    token_status, json={"error": "invalid_grant", "error_description": "bad key"}
                )
            return httpx.Response(200, json={"access_token": "ya29.test", "expires_in": 3600})
        if path == "/admin/directory/v1/users":
            start = 0 if not request.url.params.get("pageToken") else page_size
            window = users[start : start + page_size]
            body: dict[str, Any] = {"users": window}
            if start + page_size < len(users):
                body["nextPageToken"] = "p2"
            return httpx.Response(200, json=body)
        if path == "/admin/directory/v1/groups":
            return httpx.Response(200, json={"groups": GROUPS})
        if path == "/admin/directory/v1/groups/g1/members":
            return httpx.Response(200, json={"members": MEMBERS})
        if path == "/admin/directory/v1/roles":
            return httpx.Response(200, json={"items": roles})
        if path == "/admin/directory/v1/roleAssignments":
            return httpx.Response(200, json={"items": assignments})
        return httpx.Response(404, json={"error": {"message": f"no {path}"}})

    return handle


@pytest.fixture(autouse=True)
def _clean_token_cache():
    clear_token_cache()
    yield
    clear_token_cache()


# --------------------------------------------------------------------------------------
# Config / service-account validation
# --------------------------------------------------------------------------------------


def test_config_requires_subject_email_and_forbids_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        GoogleWorkspaceConfig.model_validate({"domain": "example.com"})
    with pytest.raises(ValidationError):
        GoogleWorkspaceConfig.model_validate(
            {**config(), "scopes": ["https://www.googleapis.com/auth/cloud-platform"]}
        )
    with pytest.raises(ValidationError):
        GoogleWorkspaceConfig.model_validate({**config(), "subject_email": "not-an-email"})
    validate_config("google_workspace", config())


def test_config_scopes_are_fixed_and_read_only() -> None:
    assert all(scope.endswith(".readonly") for scope in GOOGLE_SCOPES)
    assert GOOGLE_SCOPES[0].endswith("admin.directory.user.readonly")


def test_config_rejects_bad_token_or_directory_urls() -> None:
    with pytest.raises(ValidationError, match="http"):
        GoogleWorkspaceConfig.model_validate(config(token_url="oauth2.googleapis.com/token"))
    with pytest.raises(ValidationError, match="http"):
        GoogleWorkspaceConfig.model_validate(config(directory_base="ftp://example.com"))


def test_parse_service_account_rejects_missing_or_malformed_keys() -> None:
    for bad in (
        None,
        "",
        "   ",
        "{not json",
        "[]",
        '{"type": "service_account"}',
        json.dumps({"type": "authorized_user", "client_email": "a@x", "private_key": "k"}),
    ):
        with pytest.raises(GoogleWorkspaceConnectorError):
            parse_service_account(bad)


def test_parse_service_account_accepts_a_key_file(private_key_pem: str) -> None:
    parsed = parse_service_account(
        json.dumps({"client_email": "a@x", "private_key": private_key_pem, "token_uri": TOKEN_URL})
    )
    assert parsed["client_email"] == "a@x"


# --------------------------------------------------------------------------------------
# JWT assertion and token exchange
# --------------------------------------------------------------------------------------


async def test_jwt_assertion_claims_and_rs256_signature(
    service_account: dict[str, Any], public_key
) -> None:
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"access_token": "t", "expires_in": 3600})

    result = await validate(
        config(), json.dumps(service_account), transport=httpx.MockTransport(handle)
    )
    assert result["ok"] is True
    assert str(requests[0].url) == TOKEN_URL
    assert requests[0].method == "POST"
    form = dict(pair.split("=", 1) for pair in requests[0].content.decode().split("&"))
    assert form["grant_type"] == "urn%3Aietf%3Aparams%3Aoauth%3Agrant-type%3Ajwt-bearer"
    claims = jwt.decode(
        form["assertion"], options={"verify_signature": False}, algorithms=["RS256"]
    )
    assert claims["iss"] == CLIENT_EMAIL
    assert claims["aud"] == TOKEN_URL
    assert claims["sub"] == SUBJECT
    assert claims["scope"] == " ".join(GOOGLE_SCOPES)
    assert claims["exp"] - claims["iat"] == 3600
    verified = jwt.decode(form["assertion"], public_key, algorithms=["RS256"], audience=TOKEN_URL)
    assert verified["sub"] == SUBJECT


async def test_token_is_cached_across_fetches_and_refreshed_before_expiry(
    service_account: dict[str, Any],
) -> None:
    token_calls = 0

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal token_calls
        if str(request.url) == TOKEN_URL:
            token_calls += 1
            return httpx.Response(200, json={"access_token": f"t{token_calls}", "expires_in": 3600})
        return directory_handler()(request)

    secret = json.dumps(service_account)
    await fetch(config(), secret, transport=httpx.MockTransport(handle))
    await fetch(config(), secret, transport=httpx.MockTransport(handle))
    assert token_calls == 1


async def test_expired_token_is_refetched(service_account: dict[str, Any]) -> None:
    token_calls = 0

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal token_calls
        if str(request.url) == TOKEN_URL:
            token_calls += 1
            # A one-second lifetime with a 30 s refresh margin is already expired.
            return httpx.Response(200, json={"access_token": f"t{token_calls}", "expires_in": 1})
        return directory_handler()(request)

    secret = json.dumps(service_account)
    await fetch(config(), secret, transport=httpx.MockTransport(handle))
    await fetch(config(), secret, transport=httpx.MockTransport(handle))
    assert token_calls == 2


async def test_token_endpoint_errors_are_clear_and_redact_the_assertion(
    service_account: dict[str, Any],
) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400, json={"error": "invalid_grant", "error_description": "Invalid JWT Signature."}
        )

    with pytest.raises(
        GoogleWorkspaceConnectorError,
        match=re.escape("authentication failed (HTTP 400)") + ".*Invalid JWT",
    ) as info:
        await validate(config(), json.dumps(service_account), transport=httpx.MockTransport(handle))
    assert "private_key" not in str(info.value)


async def test_rejected_token_is_refreshed_once(service_account: dict[str, Any]) -> None:
    token_calls = 0
    user_calls = 0

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal token_calls, user_calls
        if str(request.url) == TOKEN_URL:
            token_calls += 1
            return httpx.Response(200, json={"access_token": f"t{token_calls}", "expires_in": 3600})
        if request.url.path == "/admin/directory/v1/users":
            user_calls += 1
            if request.headers.get("authorization") == "Bearer t1":
                return httpx.Response(401, json={"error": {"message": "Invalid Credentials"}})
            return httpx.Response(200, json={"users": USERS[:1]})
        return directory_handler()(request)

    secret = json.dumps(service_account)
    snapshot = await fetch(config(), secret, transport=httpx.MockTransport(handle))
    assert len(snapshot.accounts) == 1 and token_calls == 2 and user_calls == 2


# --------------------------------------------------------------------------------------
# Mapping and privileged classification
# --------------------------------------------------------------------------------------


def test_build_user_record_maps_core_fields_and_custom_schemas() -> None:
    record, flags = build_user_record(USERS[2], include_suspended=True, include_archived=True)
    assert record.native_id == "uid-3" and record.account_name == "user3@example.com"
    assert record.display_name == "User 3" and record.first_name == "First"
    assert record.attributes["orgUnitPath"] == "/Corp/Engineering"
    assert record.attributes["aliases"] == ["alias3@example.com"]
    assert record.attributes["isDelegatedAdmin"] is True and record.attributes["is_active"] is True
    assert record.attributes["customSchemas.HR.employeeType"] == "Staff"
    assert record.attributes["customSchemas.HR.costCenter"] == "123"
    assert flags == {
        "suspended": False,
        "archived": False,
        "super_admin": False,
        "delegated_admin": True,
        "privileged": True,
    }


def test_build_user_record_suspended_and_archived_exclusion() -> None:
    record, flags = build_user_record(
        user(2, suspended=True), include_suspended=True, include_archived=True
    )
    assert (
        record is not None
        and record.attributes["is_active"] is False
        and flags["suspended"] is True
    )
    assert build_user_record(
        user(2, suspended=True), include_suspended=False, include_archived=True
    ) == (None, {"suspended": True, "excluded": True})
    assert (
        build_user_record(user(2, archived=True), include_suspended=True, include_archived=False)[0]
        is None
    )
    assert build_user_record(
        {"primaryEmail": "no-id@example.com"}, include_suspended=True, include_archived=True
    ) == (None, {})


def test_build_user_record_falls_back_to_given_and_family_name() -> None:
    record, _ = build_user_record(
        {"id": "1", "name": {"givenName": "Grace", "familyName": "Hopper"}},
        include_suspended=True,
        include_archived=True,
    )
    assert (
        record is not None and record.display_name == "Grace Hopper" and record.account_name == "1"
    )


@pytest.mark.parametrize(
    ("role", "expected"),
    [
        ({"roleId": "superadmin", "roleName": "anything"}, True),
        ({"roleId": "x", "roleName": "_SUPER_ADMIN_ROLE_NAME"}, True),
        ({"roleId": "x", "roleName": "Other", "isSuperAdminRole": True}, True),
        ({"roleId": "x", "roleName": "Help Desk"}, False),
    ],
)
def test_role_privilege_rules(role: dict[str, Any], expected: bool) -> None:
    assert role_is_privileged(role) is expected


def test_group_and_role_entitlement_shapes() -> None:
    group = group_entitlement(GROUPS[0], "google:")
    assert group == {
        "name": "google:group:eng@example.com",
        "display_name": "Engineering",
        "description": "Eng",
        "entitlement_type": "group",
        "is_privileged": False,
        "attributes": {"group_id": "g1", "email": "eng@example.com", "member_count": 0},
    }
    role = role_entitlement(ROLES[0], "google:")
    assert role is not None and role["name"] == "google:role:_SUPER_ADMIN_ROLE_NAME"
    assert role["is_privileged"] is True and role["entitlement_type"] == "role"
    assert group_entitlement({"id": "x"}, "google:") is None
    assert role_entitlement({"roleId": "x"}, "google:") is None


# --------------------------------------------------------------------------------------
# fetch / validate
# --------------------------------------------------------------------------------------


async def test_fetch_collects_users_groups_roles_and_privilege(
    service_account: dict[str, Any],
) -> None:
    requests: list[httpx.Request] = []
    snapshot = await fetch(
        config(),
        json.dumps(service_account),
        transport=httpx.MockTransport(directory_handler(requests)),
    )
    assert [record.native_id for record in snapshot.accounts] == ["uid-1", "uid-2", "uid-3"]
    assert snapshot.groups == 1 and snapshot.roles == 3 and snapshot.suspended == 1
    assert (
        snapshot.super_admins == 1
        and snapshot.delegated_admins == 1
        and snapshot.privileged_accounts == 2
    )
    by_id = {record.native_id: record for record in snapshot.accounts}
    assert by_id["uid-1"].entitlements == [
        "google:role:_SUPER_ADMIN_ROLE_NAME",
        "google:group:eng@example.com",
    ]
    assert (
        by_id["uid-1"].attributes["is_privileged"] is True
        and by_id["uid-2"].attributes["is_privileged"] is False
    )
    assert by_id["uid-3"].attributes["is_privileged"] is True
    assert by_id["uid-3"].entitlements == ["google:role:Help Desk", "google:group:eng@example.com"]
    assert by_id["uid-2"].attributes["is_active"] is False
    entries = {entry["name"]: entry for entry in snapshot.entitlements}
    assert set(entries) == {
        "google:group:eng@example.com",
        "google:role:_SUPER_ADMIN_ROLE_NAME",
        "google:role:Help Desk",
        "google:role:Compliance",
    }
    assert entries["google:role:_SUPER_ADMIN_ROLE_NAME"]["is_privileged"] is True
    assert entries["google:role:Help Desk"]["is_privileged"] is False
    assert entries["google:group:eng@example.com"]["attributes"]["member_count"] == 2
    assert entries["google:group:eng@example.com"]["is_privileged"] is False
    # Paging followed nextPageToken; members, roles and assignments were fetched once each.
    user_requests = [
        request for request in requests if request.url.path == "/admin/directory/v1/users"
    ]
    assert [request.url.params.get("pageToken") for request in user_requests] == [None, "p2"]
    paths = [request.url.path for request in requests]
    assert paths.count("/admin/directory/v1/groups/g1/members") == 1
    assert (
        paths.count("/admin/directory/v1/roles") == 1
        and paths.count("/admin/directory/v1/roleAssignments") == 1
    )
    assert all(request.headers["authorization"] == "Bearer ya29.test" for request in requests[1:])


async def test_fetch_uses_customer_scope_when_no_domain(service_account: dict[str, Any]) -> None:
    requests: list[httpx.Request] = []
    await fetch(
        config(domain=None),
        json.dumps(service_account),
        transport=httpx.MockTransport(directory_handler(requests)),
    )
    groups = [request for request in requests if request.url.path == "/admin/directory/v1/groups"]
    assert (
        groups[0].url.params["customer"] == "my_customer" and "domain" not in groups[0].url.params
    )
    users = [request for request in requests if request.url.path == "/admin/directory/v1/users"]
    assert (
        users[0].url.params["customer"] == "my_customer"
        and users[0].url.params["projection"] == "full"
    )


async def test_fetch_can_skip_roles_and_suspended_users(service_account: dict[str, Any]) -> None:
    requests: list[httpx.Request] = []
    snapshot = await fetch(
        config(fetch_roles=False, include_suspended=False),
        json.dumps(service_account),
        transport=httpx.MockTransport(directory_handler(requests)),
    )
    assert [record.native_id for record in snapshot.accounts] == ["uid-1", "uid-3"]
    assert snapshot.roles == 0 and snapshot.suspended == 1
    assert [entry["entitlement_type"] for entry in snapshot.entitlements] == ["group"]
    assert not any(request.url.path.endswith("/roles") for request in requests)


async def test_fetch_excludes_archived_users_by_default(service_account: dict[str, Any]) -> None:
    users = [user(1, archived=True), user(2)]
    snapshot = await fetch(
        config(),
        json.dumps(service_account),
        transport=httpx.MockTransport(directory_handler(users=users, roles=[], assignments=[])),
    )
    assert [record.native_id for record in snapshot.accounts] == [
        "uid-2"
    ] and snapshot.archived == 1
    snapshot = await fetch(
        config(include_archived=True),
        json.dumps(service_account),
        transport=httpx.MockTransport(directory_handler(users=users, roles=[], assignments=[])),
    )
    assert len(snapshot.accounts) == 2


async def test_fetch_maps_group_members_by_email(service_account: dict[str, Any]) -> None:
    snapshot = await fetch(
        config(fetch_roles=False),
        json.dumps(service_account),
        transport=httpx.MockTransport(directory_handler()),
    )
    members = {
        record.native_id
        for record in snapshot.accounts
        if "google:group:eng@example.com" in record.entitlements
    }
    assert members == {"uid-1", "uid-3"}


async def test_validate_reports_steps_and_preview(service_account: dict[str, Any]) -> None:
    requests: list[httpx.Request] = []
    result = await validate(
        config(),
        json.dumps(service_account),
        transport=httpx.MockTransport(directory_handler(requests)),
    )
    assert result["ok"] is True
    assert [step["step"] for step in result["steps"]] == ["token", "users", "groups", "roles"]
    assert result["sample_count"] == 2 and result["groups"] == 1 and result["roles"] == 3
    assert result["records"][0]["native_id"] == "uid-1"
    assert result["subject_email"] == SUBJECT and result["domain"] == "example.com"
    users = [request for request in requests if request.url.path == "/admin/directory/v1/users"]
    assert users[0].url.params["maxResults"] == "10"


async def test_validate_skips_the_roles_step_when_disabled(service_account: dict[str, Any]) -> None:
    result = await validate(
        config(fetch_roles=False),
        json.dumps(service_account),
        transport=httpx.MockTransport(directory_handler()),
    )
    assert [step["step"] for step in result["steps"]] == ["token", "users", "groups"]


async def test_missing_key_is_a_clear_error_before_any_request(
    service_account: dict[str, Any],
) -> None:
    requests: list[httpx.Request] = []
    with pytest.raises(GoogleWorkspaceConnectorError, match="service_account_json is required"):
        await validate(config(), None, transport=httpx.MockTransport(directory_handler(requests)))
    assert requests == []


# --------------------------------------------------------------------------------------
# Errors, SSRF
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "fragment"),
    [
        (401, "rejected the request (HTTP 401)"),
        (403, "rejected the request (HTTP 403)"),
        (404, "not found"),
        (429, "throttling"),
        (500, "failed (HTTP 500)"),
    ],
)
async def test_directory_error_statuses(
    service_account: dict[str, Any], status: int, fragment: str
) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if str(request.url) == TOKEN_URL:
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        return httpx.Response(status, json={"error": {"message": "Directory unavailable"}})

    with pytest.raises(GoogleWorkspaceConnectorError, match=re.escape(fragment)):
        await fetch(config(), json.dumps(service_account), transport=httpx.MockTransport(handle))


async def test_error_messages_never_contain_the_access_token_or_key(
    service_account: dict[str, Any],
) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if str(request.url) == TOKEN_URL:
            return httpx.Response(
                200, json={"access_token": "ya29.secret-token", "expires_in": 3600}
            )
        return httpx.Response(
            403, json={"error": {"message": "forbidden for bearer ya29.secret-token"}}
        )

    with pytest.raises(GoogleWorkspaceConnectorError) as info:
        await fetch(config(), json.dumps(service_account), transport=httpx.MockTransport(handle))
    assert "ya29.secret-token" not in str(info.value)
    assert service_account["private_key"].strip() not in str(info.value)


async def test_non_json_and_oversized_responses_are_errors(service_account: dict[str, Any]) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if str(request.url) == TOKEN_URL:
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        return httpx.Response(200, text="<html>")

    with pytest.raises(GoogleWorkspaceConnectorError, match="non-JSON"):
        await fetch(config(), json.dumps(service_account), transport=httpx.MockTransport(handle))

    def huge(request: httpx.Request) -> httpx.Response:
        if str(request.url) == TOKEN_URL:
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        return httpx.Response(200, headers={"content-length": str(51 * 1024 * 1024)}, content="{}")

    with pytest.raises(GoogleWorkspaceConnectorError, match="exceeded"):
        await fetch(config(), json.dumps(service_account), transport=httpx.MockTransport(huge))


async def test_timeout_and_connection_errors_are_unreachable_messages(
    service_account: dict[str, Any],
) -> None:
    def timeout(request: httpx.Request) -> httpx.Response:
        if str(request.url) == TOKEN_URL:
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        raise httpx.ReadTimeout("slow", request=request)

    def reset(request: httpx.Request) -> httpx.Response:
        if str(request.url) == TOKEN_URL:
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(GoogleWorkspaceConnectorError, match="timed out"):
        await fetch(config(), json.dumps(service_account), transport=httpx.MockTransport(timeout))
    with pytest.raises(GoogleWorkspaceConnectorError, match="Could not reach"):
        await fetch(config(), json.dumps(service_account), transport=httpx.MockTransport(reset))


async def test_private_token_or_directory_urls_are_blocked_before_any_request(
    service_account: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.core.net as net

    monkeypatch.setattr(net, "_resolve_all", lambda host: ("10.0.0.5",))
    requests: list[httpx.Request] = []
    with pytest.raises(OutboundURLBlocked):
        await fetch(
            config(),
            json.dumps(service_account),
            transport=httpx.MockTransport(directory_handler(requests)),
        )
    assert requests == []


async def test_plain_http_token_url_is_refused_by_default(
    service_account: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.core.net as net

    monkeypatch.setattr(net, "_resolve_all", lambda host: ("8.8.8.8",))
    monkeypatch.setattr(net, "get_settings", lambda: _settings(allow_private=False))
    with pytest.raises(OutboundURLBlocked, match="https"):
        await fetch(
            config(
                token_url="http://oauth2.googleapis.com/token",
                directory_base="http://admin.googleapis.com/admin/directory/v1",
            ),
            json.dumps(service_account),
            transport=httpx.MockTransport(directory_handler()),
        )


def _settings(*, allow_private: bool):
    from app.core.settings import Settings

    return Settings(allow_private_urls=allow_private, env="test")


# --------------------------------------------------------------------------------------
# Registry
# --------------------------------------------------------------------------------------


async def test_registry_dispatches_test_and_fetch(
    service_account: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        google_workspace, "TRANSPORT_OVERRIDE", httpx.MockTransport(directory_handler(page_size=10))
    )
    result = await connector_test_connection(
        "google_workspace", config(), json.dumps(service_account)
    )
    assert result["ok"] is True
    payload = await fetch_snapshot("google_workspace", config(), json.dumps(service_account))
    assert len(payload["accounts"]) == 3 and payload["groups"] == 1 and payload["roles"] == 3
    assert payload["super_admins"] == 1 and payload["privileged_accounts"] == 2
    with pytest.raises(ConnectorError, match="Unknown source type"):
        validate_config("google", config())


async def test_registry_wraps_connector_and_ssrf_errors(
    service_account: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        google_workspace,
        "TRANSPORT_OVERRIDE",
        httpx.MockTransport(directory_handler(token_status=400)),
    )
    with pytest.raises(ConnectorError, match="authentication failed"):
        await connector_test_connection("google_workspace", config(), json.dumps(service_account))
    with pytest.raises(ConnectorError, match="authentication failed"):
        await fetch_snapshot("google_workspace", config(), json.dumps(service_account))
    with pytest.raises(ConnectorError, match="not valid JSON"):
        await fetch_snapshot("google_workspace", config(), "not-json")
