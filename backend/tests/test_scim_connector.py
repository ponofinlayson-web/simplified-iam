"""SCIM 2.0 connector tests with a mocked HTTP transport (no live server, no network)."""

from __future__ import annotations

import base64
import re
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

import app.services.connectors.scim as scim
from app.core.net import OutboundURLBlocked
from app.schemas.source import ScimConfig
from app.services.connectors import ConnectorError, fetch_snapshot, validate_config
from app.services.connectors import test_connection as connector_test_connection
from app.services.connectors.scim import ScimConnectorError, fetch, validate
from app.services.connectors.scim_mapping import build_user_record, work_email
from app.services.connectors.web_api import clear_token_cache as clear_web_api_tokens

BASE = "https://scim.example.com"
TOKEN_URL = f"{BASE}/oauth/token"
SECRET = "scim-bearer-token"


def scim_page(
    resources: list[dict[str, Any]],
    *,
    total: int | None = None,
    start: int = 1,
    per_page: int | None = None,
) -> dict[str, Any]:
    return {
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:ListResponse"],
        "totalResults": len(resources) if total is None else total,
        "startIndex": start,
        "itemsPerPage": len(resources) if per_page is None else per_page,
        "Resources": resources,
    }


def user(number: int, **overrides: Any) -> dict[str, Any]:
    record: dict[str, Any] = {
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:User"],
        "id": f"user-{number}",
        "userName": f"user{number}",
        "name": {"formatted": f"User {number}", "givenName": "First", "familyName": "Last"},
        "active": True,
        "emails": [{"value": f"user{number}@example.com", "type": "work", "primary": True}],
        "groups": [{"value": "eng-id", "display": "Engineering", "$ref": f"{BASE}/Groups/eng-id"}],
        "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User": {
            "department": "Platform",
            "manager": {"value": "boss@example.com"},
            "employeeNumber": f"E{number}",
        },
        "meta": {"created": "2024-01-01T00:00:00Z", "lastModified": "2024-06-01T00:00:00Z"},
    }
    record.update(overrides)
    return record


GROUPS = [
    {
        "id": "eng-id",
        "displayName": "Engineering",
        "members": [{"value": "user-1"}, {"value": f"{BASE}/Users/user-2"}],
    },
    {"id": "ops-id", "displayName": "Operations", "members": []},
]


def config(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {"base_url": BASE, "auth": {"type": "bearer"}}
    base.update(overrides)
    return base


def directory_handler(
    requests: list[httpx.Request] | None = None,
    users: list[dict[str, Any]] | None = None,
    groups: list[dict[str, Any]] | None = None,
    page_size: int = 2,
):
    """A SCIM server answering ``/Users`` (paged by ``startIndex``) and ``/Groups``."""
    users = [user(number) for number in range(1, 4)] if users is None else users
    groups = GROUPS if groups is None else groups

    def handle(request: httpx.Request) -> httpx.Response:
        if requests is not None:
            requests.append(request)
        if request.url.path == "/Users":
            start = int(request.url.params.get("startIndex", 1))
            count = int(request.url.params.get("count", page_size))
            window = users[start - 1 : start - 1 + count]
            return httpx.Response(200, json=scim_page(window, total=len(users), start=start))
        if request.url.path == "/Groups":
            return httpx.Response(200, json=scim_page(groups, total=len(groups)))
        detail = f"no {request.url.path}"
        return httpx.Response(
            404,
            json={
                "schemas": ["urn:ietf:params:scim:api:messages:2.0:Error"],
                "detail": detail,
            },
        )

    return handle


@pytest.fixture(autouse=True)
def _clean_token_cache():
    clear_web_api_tokens()
    yield
    clear_web_api_tokens()


# --------------------------------------------------------------------------------------
# Config validation
# --------------------------------------------------------------------------------------


def test_config_requires_base_url_and_forbids_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        ScimConfig.model_validate({"auth": {"type": "bearer"}})
    with pytest.raises(ValidationError):
        ScimConfig.model_validate({**config(), "group_membership": "both"})
    with pytest.raises(ValidationError):
        ScimConfig.model_validate({**config(), "unexpected": True})
    validate_config("scim", config())
    validate_config(
        "scim",
        config(
            auth={"type": "oauth2_client_credentials", "token_url": TOKEN_URL, "client_id": "c"}
        ),
    )


def test_config_requires_an_http_scheme() -> None:
    with pytest.raises(ValidationError, match="http://"):
        ScimConfig.model_validate({"base_url": "scim.example.com"})


def test_urls_and_allowed_hosts() -> None:
    parsed = ScimConfig.model_validate(config(allowed_hosts=["cdn.example.com/"]))
    assert parsed.users_url() == f"{BASE}/Users"
    assert parsed.groups_url() == f"{BASE}/Groups"
    assert parsed.resolved_allowed_hosts == {"scim.example.com", "cdn.example.com"}
    trailing = ScimConfig.model_validate(config(base_url=f"{BASE}/"))
    assert trailing.users_url() == f"{BASE}/Users"


def test_registry_validates_scim_configs() -> None:
    with pytest.raises(ValidationError, match="auth.type must be"):
        ScimConfig.model_validate(config(auth={"type": "api_key", "header_name": "X-Key"}))


# --------------------------------------------------------------------------------------
# Mapping
# --------------------------------------------------------------------------------------


def test_work_email_prefers_work_then_primary_then_any() -> None:
    assert (
        work_email(
            {
                "emails": [
                    {"value": "home@x.com", "type": "home"},
                    {"value": "work@x.com", "type": "work"},
                ]
            }
        )
        == "work@x.com"
    )
    assert (
        work_email({"emails": [{"value": "a@x.com"}, {"value": "b@x.com", "primary": True}]})
        == "b@x.com"
    )
    assert work_email({"emails": [{"value": "only@x.com", "type": "other"}]}) == "only@x.com"
    assert work_email({"emails": []}) is None and work_email({}) is None


def test_build_user_record_maps_core_and_enterprise_attributes() -> None:
    record, inactive = build_user_record(user(7))
    assert inactive is False
    assert record.native_id == "user-7" and record.account_name == "user7"
    assert record.display_name == "User 7" and record.email == "user7@example.com"
    assert record.department == "Platform" and record.manager == "boss@example.com"
    assert record.first_name == "First" and record.last_name == "Last"
    attributes = record.attributes
    assert attributes["employeeNumber"] == "E7"
    assert attributes["meta_last_modified"] == "2024-06-01T00:00:00Z"
    assert attributes["is_active"] is True
    assert "schemas" not in attributes and "emails" not in attributes


def test_build_user_record_handles_inactive_missing_and_odd_input() -> None:
    record, inactive = build_user_record(user(1, active=False))
    assert inactive is True and record is not None
    assert record.attributes["is_active"] is False
    assert build_user_record({"userName": "no-id"})[0] is None
    record, _ = build_user_record(
        {"id": "x", "userName": "x", "name": "not-a-dict", "emails": "junk", "active": None}
    )
    assert (
        record is not None and record.account_name == "x" and record.attributes["is_active"] is True
    )
    record, _ = build_user_record(
        {"id": "y", "userName": "y", "addresses": [{"locality": "Berlin"}], "displayName": "Why"}
    )
    assert record is not None and record.location == "Berlin" and record.display_name == "Why"


# --------------------------------------------------------------------------------------
# Transport: auth, paging, membership
# --------------------------------------------------------------------------------------


async def test_bearer_auth_and_user_groups_membership() -> None:
    requests: list[httpx.Request] = []
    snapshot = await fetch(
        config(page_size=2),
        SECRET,
        transport=httpx.MockTransport(directory_handler(requests, page_size=2)),
    )
    assert [request.headers["authorization"] for request in requests] == [f"Bearer {SECRET}"] * len(
        requests
    )
    assert len(snapshot.accounts) == 3
    assert snapshot.pages == 3 and snapshot.group_pages == 1 and snapshot.groups == 2
    assert snapshot.accounts[0].entitlements == ["scim:group:Engineering"]
    assert snapshot.accounts[0].entitlement_types == {"scim:group:Engineering": "group"}
    assert [entry["name"] for entry in snapshot.entitlements] == [
        "scim:group:Engineering",
        "scim:group:Operations",
    ]
    assert all(entry["is_privileged"] is False for entry in snapshot.entitlements)
    assert snapshot.entitlements[0]["attributes"] == {"group_id": "eng-id", "member_count": 3}
    assert snapshot.total_results == 3 and snapshot.membership_mode == "user_groups"


async def test_group_members_mode_reads_membership_from_groups() -> None:
    snapshot = await fetch(
        config(group_membership="group_members"),
        SECRET,
        transport=httpx.MockTransport(directory_handler(page_size=10)),
    )
    by_id = {record.native_id: record.entitlements for record in snapshot.accounts}
    assert by_id == {
        "user-1": ["scim:group:Engineering"],
        "user-2": ["scim:group:Engineering"],
        "user-3": [],
    }
    assert snapshot.membership_mode == "group_members"


async def test_group_reference_without_display_falls_back_to_ref_last_segment() -> None:
    users = [{"id": "u1", "userName": "u1", "groups": [{"$ref": f"{BASE}/Groups/42"}]}]
    groups = [{"id": "42", "displayName": "42"}]
    snapshot = await fetch(
        config(),
        SECRET,
        transport=httpx.MockTransport(directory_handler(users=users, groups=groups)),
    )
    assert snapshot.accounts[0].entitlements == ["scim:group:42"]


async def test_paging_follows_start_index_and_stops_on_short_page() -> None:
    requests: list[httpx.Request] = []
    await fetch(
        config(page_size=2),
        SECRET,
        transport=httpx.MockTransport(directory_handler(requests, page_size=2)),
    )
    user_requests = [request for request in requests if request.url.path == "/Users"]
    assert [request.url.params["startIndex"] for request in user_requests] == ["1", "3"]


async def test_short_final_page_is_normal_and_empty_directory_is_zero_accounts() -> None:
    five = [user(number) for number in range(1, 6)]
    snapshot = await fetch(
        config(page_size=2),
        SECRET,
        transport=httpx.MockTransport(directory_handler(users=five, page_size=2)),
    )
    assert len(snapshot.accounts) == 5 and snapshot.pages == 4
    empty = await fetch(
        config(), SECRET, transport=httpx.MockTransport(directory_handler(users=[], groups=[]))
    )
    assert empty.accounts == [] and empty.entitlements == [] and empty.pages == 2


async def test_server_that_ignores_count_and_narrows_pages_still_terminates() -> None:
    """A server capping pages below ``count`` must not make the client loop forever."""
    calls = 0

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        if request.url.path == "/Users":
            calls += 1
            start = int(request.url.params["startIndex"])
            return httpx.Response(
                200, json=scim_page([user(1 + start)], total=3, start=start, per_page=1)
            )
        return httpx.Response(200, json=scim_page([]))

    snapshot = await fetch(config(page_size=100), SECRET, transport=httpx.MockTransport(handle))
    assert len(snapshot.accounts) == 3 and calls == 3 and snapshot.pages == 4
    assert snapshot.total_results == 3


async def test_user_filter_is_sent_as_a_scim_filter() -> None:
    requests: list[httpx.Request] = []
    await fetch(
        config(user_filter='userType eq "Employee"'),
        SECRET,
        transport=httpx.MockTransport(directory_handler(requests)),
    )
    filters = [request.url.params["filter"] for request in requests if request.url.path == "/Users"]
    assert filters == ['userType eq "Employee"']


async def test_inactive_users_are_disabled_accounts_or_excluded() -> None:
    users = [user(1), user(2, active=False)]
    snapshot = await fetch(
        config(), SECRET, transport=httpx.MockTransport(directory_handler(users=users))
    )
    assert len(snapshot.accounts) == 2 and snapshot.inactive_users == 1
    assert [record.attributes["is_active"] for record in snapshot.accounts] == [True, False]
    snapshot = await fetch(
        config(include_inactive=False),
        SECRET,
        transport=httpx.MockTransport(directory_handler(users=users)),
    )
    assert len(snapshot.accounts) == 1 and snapshot.inactive_users == 1


async def test_basic_auth_sends_http_basic() -> None:
    requests: list[httpx.Request] = []
    await fetch(
        config(auth={"type": "basic", "username": "svc"}),
        "pw",
        transport=httpx.MockTransport(directory_handler(requests)),
    )
    expected = base64.b64encode(b"svc:pw").decode()
    assert requests[0].headers["authorization"] == f"Basic {expected}"


async def test_oauth2_reuses_the_web_api_token_cache_and_refreshes_once_on_401() -> None:
    token_calls = 0
    user_calls = 0

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal token_calls, user_calls
        if str(request.url) == TOKEN_URL:
            token_calls += 1
            return httpx.Response(
                200, json={"access_token": f"tok-{token_calls}", "expires_in": 3600}
            )
        if request.url.path == "/Users":
            user_calls += 1
            if request.headers.get("authorization") == "Bearer tok-1":
                return httpx.Response(
                    401, json={"detail": "expired"}, headers={"www-authenticate": "Bearer"}
                )
            return httpx.Response(200, json=scim_page([user(1)]))
        return httpx.Response(200, json=scim_page(GROUPS))

    oauth = config(
        auth={
            "type": "oauth2_client_credentials",
            "token_url": TOKEN_URL,
            "client_id": "c",
        }
    )
    snapshot = await fetch(oauth, SECRET, transport=httpx.MockTransport(handle))
    assert len(snapshot.accounts) == 1 and token_calls == 2 and user_calls == 2
    token_calls = user_calls = 0
    await fetch(oauth, SECRET, transport=httpx.MockTransport(handle))
    assert token_calls == 0


async def test_oauth2_bad_client_secret_is_a_clear_error() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if str(request.url) == TOKEN_URL:
            return httpx.Response(401, json={"error": "invalid_client"})
        return httpx.Response(200, json=scim_page([]))

    oauth = config(
        auth={"type": "oauth2_client_credentials", "token_url": TOKEN_URL, "client_id": "c"}
    )
    with pytest.raises(ScimConnectorError, match="client"):
        await fetch(oauth, SECRET, transport=httpx.MockTransport(handle))


# --------------------------------------------------------------------------------------
# Errors, SSRF, redirects
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "body", "fragment"),
    [
        (401, {"detail": "bad token"}, "authentication failed (HTTP 401)"),
        (403, {"detail": "nope"}, "authentication failed (HTTP 403)"),
        (404, {"detail": "not here"}, "not found (HTTP 404)"),
        (429, {}, "throttling"),
        (500, {"detail": "boom"}, "failed (HTTP 500)"),
    ],
)
async def test_error_statuses_become_clear_messages(
    status: int, body: dict[str, Any], fragment: str
) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json=body)

    with pytest.raises(ScimConnectorError, match=re.escape(fragment)):
        await fetch(config(), SECRET, transport=httpx.MockTransport(handle))


async def test_error_messages_never_contain_the_secret() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"detail": f"rejected {SECRET}"})

    with pytest.raises(ScimConnectorError) as info:
        await fetch(config(), SECRET, transport=httpx.MockTransport(handle))
    assert SECRET not in str(info.value)


async def test_non_json_and_malformed_list_responses_are_errors() -> None:
    with pytest.raises(ScimConnectorError, match="non-JSON"):
        await fetch(
            config(),
            SECRET,
            transport=httpx.MockTransport(lambda request: httpx.Response(200, text="<html>")),
        )
    with pytest.raises(ScimConnectorError, match="not an array"):
        await fetch(
            config(),
            SECRET,
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json={"Resources": "x"})
            ),
        )
    with pytest.raises(ScimConnectorError, match="non-numeric"):
        await fetch(
            config(),
            SECRET,
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json={"Resources": [], "totalResults": "many"})
            ),
        )


async def test_oversized_response_is_rejected() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-length": str(scim.http_common.MAX_RESPONSE_MB * 1024 * 1024 + 1)},
            content="{}",
        )

    with pytest.raises(ScimConnectorError, match="exceeded"):
        await fetch(config(), SECRET, transport=httpx.MockTransport(handle))


async def test_redirects_are_followed_only_within_the_allow_list(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.core.net as net

    monkeypatch.setattr(net, "_resolve_all", lambda host: ("8.8.8.8",))

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/Users":
            return httpx.Response(302, headers={"location": f"{BASE}/v2/Users"})
        if request.url.path == "/v2/Users":
            return httpx.Response(200, json=scim_page([user(1)]))
        return httpx.Response(200, json=scim_page([]))

    snapshot = await fetch(config(), SECRET, transport=httpx.MockTransport(handle))
    assert len(snapshot.accounts) == 1

    def elsewhere(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/Users":
            return httpx.Response(302, headers={"location": "https://evil.example.net/Users"})
        return httpx.Response(200, json=scim_page([]))

    with pytest.raises((ScimConnectorError, OutboundURLBlocked)):
        await fetch(config(), SECRET, transport=httpx.MockTransport(elsewhere))


async def test_private_base_url_is_blocked_before_any_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.core.net as net

    monkeypatch.setattr(net, "_resolve_all", lambda host: ("10.0.0.5",))
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=scim_page([]))

    with pytest.raises(OutboundURLBlocked):
        await fetch(config(), SECRET, transport=httpx.MockTransport(handle))
    assert requests == []


async def test_timeout_and_connection_errors_are_unreachable_messages() -> None:
    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    def reset(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(ScimConnectorError, match="timed out"):
        await fetch(config(), SECRET, transport=httpx.MockTransport(timeout))
    with pytest.raises(ScimConnectorError, match="Could not reach"):
        await fetch(config(), SECRET, transport=httpx.MockTransport(reset))


# --------------------------------------------------------------------------------------
# validate / registry
# --------------------------------------------------------------------------------------


async def test_validate_reports_steps_and_preview_rows() -> None:
    requests: list[httpx.Request] = []
    result = await validate(
        config(), SECRET, transport=httpx.MockTransport(directory_handler(requests, page_size=10))
    )
    assert result["ok"] is True and result["sample_count"] == 3
    assert [step["step"] for step in result["steps"]] == ["users", "groups"]
    assert result["steps"][0]["message"] == "Users page 1 returned 3 of 3"
    assert result["records"][0]["native_id"] == "user-1"
    assert result["groups"] == 2 and result["membership_mode"] == "user_groups"
    assert result["auth_type"] == "bearer"
    assert [request.url.params["count"] for request in requests] == ["10", "10"]


async def test_validate_oauth2_adds_a_token_step() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if str(request.url) == TOKEN_URL:
            return httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
        return httpx.Response(
            200, json=scim_page([user(1)] if request.url.path == "/Users" else [])
        )

    result = await validate(
        config(
            auth={"type": "oauth2_client_credentials", "token_url": TOKEN_URL, "client_id": "c"}
        ),
        SECRET,
        transport=httpx.MockTransport(handle),
    )
    assert [step["step"] for step in result["steps"]] == ["token", "users", "groups"]


async def test_validate_failure_is_a_step_free_error_with_detail() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"detail": "insufficient scope"})

    with pytest.raises(ScimConnectorError, match="insufficient scope"):
        await validate(config(), SECRET, transport=httpx.MockTransport(handle))


async def test_registry_dispatches_test_and_fetch_for_scim(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        scim, "TRANSPORT_OVERRIDE", httpx.MockTransport(directory_handler(page_size=10))
    )
    result = await connector_test_connection("scim", config(), SECRET)
    assert result["ok"] is True
    payload = await fetch_snapshot("scim", config(), SECRET)
    assert len(payload["accounts"]) == 3 and payload["groups"] == 2
    assert payload["membership_mode"] == "user_groups"
    with pytest.raises(ConnectorError, match="Unknown source type"):
        validate_config("scim2", config())


async def test_registry_wraps_connector_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        scim,
        "TRANSPORT_OVERRIDE",
        httpx.MockTransport(lambda request: httpx.Response(500, json={"detail": "down"})),
    )
    with pytest.raises(ConnectorError, match="down"):
        await connector_test_connection("scim", config(), SECRET)
    with pytest.raises(ConnectorError, match="down"):
        await fetch_snapshot("scim", config(), SECRET)
