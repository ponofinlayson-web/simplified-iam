"""Web API connector tests with a mocked HTTP transport (no live API, no network)."""

from __future__ import annotations

import base64
import json
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

import app.services.connectors.web_api as web_api
from app.core import net
from app.core.net import OutboundURLBlocked
from app.schemas.source import WebApiConfig, WebApiPagination
from app.services.connectors import ConnectorError, fetch_snapshot, validate_config
from app.services.connectors import test_connection as connector_test_connection
from app.services.connectors.web_api import (
    WebApiConnectorError,
    clear_token_cache,
    extract_path,
    fetch,
    map_record,
    preview,
    validate,
)

BASE = "https://api.example.com"
TOKEN_URL = f"{BASE}/oauth/token"
SECRET = "s3cr3t-token-value"

FIELD_MAP = {
    "native_id": "id",
    "account_name": "login",
    "email": "email",
    "display_name": "name",
    "department": "department.name",
    "is_active": "enabled",
}


def base_config(**overrides: Any) -> dict[str, Any]:
    """A valid Web API config with sensible defaults, ready to be specialised."""
    config: dict[str, Any] = {
        "base_url": BASE,
        "auth": {"type": "none"},
        "headers": {"X-Client": "simplified-iam"},
        "accounts": {
            "endpoint": "/v1/users",
            "method": "GET",
            "request_body": {},
            "record_path": "data.items",
            "field_map": dict(FIELD_MAP),
        },
        "entitlements": {
            "mode": "account_field",
            "field": "roles",
            "separator": "|",
            "type": "role",
        },
        "pagination": {"type": "none", "page_size": 2},
        "timeout_seconds": 20,
        "max_pages": 50,
    }
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(config.get(key), dict):
            config[key] = {**config[key], **value}
        else:
            config[key] = value
    return config


def user(uid: str, roles: str = "admins|developers", **extra: Any) -> dict[str, Any]:
    return {
        "id": uid,
        "login": f"{uid}@example.com",
        "email": f"{uid}@example.com",
        "name": uid.title(),
        "enabled": True,
        "roles": roles,
        "department": {"name": "Engineering"},
        **extra,
    }


USERS = [
    user("u1"),
    user("u2", roles="developers"),
    user("u3", roles="", enabled=False),
    user("u4", roles="admins|developers|ops"),
]


def page(records: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
    return {"data": {"items": records}, **extra}


class Recorder:
    """Records every request so tests can assert on paging, headers and retries."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.handler: Any = self._default

    def _default(self, request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=page(USERS[:2]))

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.handler(request)

    def urls(self) -> list[str]:
        return [str(request.url) for request in self.requests]

    def headers(self, name: str) -> list[str | None]:
        return [request.headers.get(name) for request in self.requests]


class StaticTransport(httpx.AsyncBaseTransport):
    """Async transport returning one canned JSON body for any request."""

    def __init__(self, body: Any) -> None:
        self.body = body

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=self.body)


@pytest.fixture(autouse=True)
def _clean_token_cache():
    clear_token_cache()
    yield
    clear_token_cache()


@pytest.fixture
def resolves_to(monkeypatch: pytest.MonkeyPatch):
    """Pin DNS answers and the private-URL setting for SSRF tests."""

    def _apply(*addresses: str, allow_private: bool = False) -> None:
        monkeypatch.setattr(net, "_resolve_all", lambda host: addresses)
        monkeypatch.setattr(net, "get_settings", lambda: _settings(allow_private=allow_private))

    return _apply


def _settings(*, allow_private: bool):
    """A Settings stand-in exposing only what the net guard reads."""
    from app.core.settings import Settings

    return Settings(allow_private_urls=allow_private, env="test")


def oauth_config(**auth: Any) -> dict[str, Any]:
    return base_config(
        auth={
            "type": "oauth2_client_credentials",
            "token_url": TOKEN_URL,
            "client_id": "client-1",
            "scope": "read:users",
            **auth,
        }
    )


# --------------------------------------------------------------------------------------
# Config validation
# --------------------------------------------------------------------------------------


def test_config_requires_base_url_and_native_id_mapping() -> None:
    with pytest.raises(ValidationError, match="base_url"):
        WebApiConfig.model_validate({**base_config(), "base_url": ""})
    with pytest.raises(ValidationError, match="field_map must map native_id"):
        WebApiConfig.model_validate(base_config(accounts={"field_map": {"email": "email"}}))


def test_config_rejects_unknown_auth_type_and_secret_fields() -> None:
    with pytest.raises(ValidationError):
        WebApiConfig.model_validate(base_config(auth={"type": "ntlm"}))
    # Secrets must never ride along in the config JSON.
    with pytest.raises(ValidationError, match="token"):
        WebApiConfig.model_validate(base_config(auth={"type": "bearer", "token": "abc"}))
    with pytest.raises(ValidationError, match="api_key"):
        WebApiConfig.model_validate(
            base_config(auth={"type": "api_key", "header_name": "X-API-Key", "api_key": "abc"})
        )


def test_config_requires_oauth2_token_url_and_client_id() -> None:
    with pytest.raises(ValidationError, match="token_url"):
        WebApiConfig.model_validate(base_config(auth={"type": "oauth2_client_credentials"}))
    with pytest.raises(ValidationError, match="client_id"):
        WebApiConfig.model_validate(
            base_config(auth={"type": "oauth2_client_credentials", "token_url": TOKEN_URL})
        )


def test_config_validates_pagination_requirements() -> None:
    with pytest.raises(ValidationError, match="offset_param"):
        WebApiConfig.model_validate(base_config(pagination={"type": "limit_offset"}))
    with pytest.raises(ValidationError, match="cursor_param and cursor_path"):
        WebApiConfig.model_validate(base_config(pagination={"type": "cursor"}))
    with pytest.raises(ValidationError, match="next_link_path"):
        WebApiConfig.model_validate(base_config(pagination={"type": "next_link"}))


def test_config_rejects_invalid_header_names() -> None:
    with pytest.raises(ValidationError, match="invalid header name"):
        WebApiConfig.model_validate(base_config(headers={"X Bad": "1"}))


def test_resolved_allowed_hosts_defaults_to_base_host() -> None:
    config = WebApiConfig.model_validate(base_config())
    assert config.resolved_allowed_hosts == {"api.example.com"}
    extended = WebApiConfig.model_validate(
        base_config(allowed_hosts=["CDN.Example.com/", "api.example.com"])
    )
    assert extended.resolved_allowed_hosts == {"api.example.com", "cdn.example.com"}


@pytest.mark.parametrize(
    ("unit", "start", "index", "expected"),
    [
        ("records", None, 0, 0),
        ("records", None, 3, 6),
        ("records", 20, 2, 24),
        ("pages", None, 0, 1),
        ("pages", None, 3, 4),
        ("pages", 1, 3, 4),
    ],
)
def test_offset_value_semantics(unit: str, start: int | None, index: int, expected: int) -> None:
    pagination = WebApiConfig.model_validate(
        base_config(
            pagination={
                "type": "limit_offset",
                "page_size": 2,
                "offset_param": "page",
                "offset_unit": unit,
                **({"offset_start": start} if start is not None else {}),
            },
        )
    ).pagination
    assert pagination.offset_value(index) == expected


# --------------------------------------------------------------------------------------
# JSONPath-lite extraction
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("", {"data": {"items": [1, 2]}, "result": [{"users": [{"id": 7}]}], "a": 1}),
        ("$", {"data": {"items": [1, 2]}, "result": [{"users": [{"id": 7}]}], "a": 1}),
        ("a", 1),
        ("data.items", [1, 2]),
        ("$.data.items", [1, 2]),
        ("result[0].users", [{"id": 7}]),
        ("result.0.users", [{"id": 7}]),
        ("data.items[1]", 2),
        ("data.items.1", 2),
    ],
)
def test_extract_path_supports_dotted_bracket_and_root_syntax(path: str, expected: Any) -> None:
    payload = {"data": {"items": [1, 2]}, "result": [{"users": [{"id": 7}]}], "a": 1}
    assert extract_path(payload, path) == expected


@pytest.mark.parametrize(
    "path",
    ["data.missing", "result[5].users", "data.items.nope", "nope.deep", "result.users"],
)
def test_extract_path_missing_path_is_a_clear_error(path: str) -> None:
    payload = {"data": {"items": [1, 2]}, "result": [{"users": [{"id": 7}]}]}
    with pytest.raises(WebApiConnectorError, match="not found|out of range|not an object"):
        extract_path(payload, path)


def test_extract_path_reports_a_non_array_for_index() -> None:
    with pytest.raises(WebApiConnectorError, match="not an array"):
        extract_path({"data": {"items": {"a": 1}}}, "data.items[0]")


# --------------------------------------------------------------------------------------
# record_path / field_map mapping
# --------------------------------------------------------------------------------------


def test_map_record_resolves_nested_paths_and_entitlements() -> None:
    config = WebApiConfig.model_validate(base_config())
    record, reason = map_record(user("u1"), config)
    assert reason is None
    assert record is not None
    assert record.native_id == "u1"
    assert record.account_name == "u1@example.com"
    assert record.email == "u1@example.com"
    assert record.department == "Engineering"  # nested department.name
    assert record.attributes["is_active"] is True
    assert record.entitlements == ["admins", "developers"]
    assert record.entitlement_types == {"admins": "role", "developers": "role"}


def test_map_record_tolerates_missing_optional_fields() -> None:
    config = WebApiConfig.model_validate(base_config())
    record, reason = map_record({"id": "u9"}, config)
    assert reason is None and record is not None
    assert record.native_id == "u9"
    assert record.email is None
    assert record.account_name == "u9"
    assert record.attributes["is_active"] is True


def test_map_record_skips_records_without_native_id() -> None:
    config = WebApiConfig.model_validate(base_config())
    record, reason = map_record({"login": "no-id"}, config)
    assert record is None
    assert reason is not None and "native_id" in reason


def test_map_record_accepts_list_and_delimited_entitlements() -> None:
    config = WebApiConfig.model_validate(base_config())
    listed, _ = map_record(user("u1", roles=["a", "b", "a"]), config)
    assert listed is not None and listed.entitlements == ["a", "b"]
    single, _ = map_record(user("u2", roles="only-one"), config)
    assert single is not None and single.entitlements == ["only-one"]


@pytest.mark.parametrize(
    ("raw", "expected"), [(True, True), (False, False), (1, True), (0, False), ("yes", True)]
)
def test_map_record_interprets_is_active_values(raw: Any, expected: bool) -> None:
    config = WebApiConfig.model_validate(base_config())
    record, _ = map_record(user("u1", enabled=raw), config)
    assert record is not None and record.attributes["is_active"] is expected


async def test_fetch_counts_skipped_records() -> None:
    records = page([USERS[0], {"login": "no-id"}, USERS[1]])
    snapshot = await fetch(base_config(), None, transport=StaticTransport(records))
    assert snapshot.entries_skipped == 1
    assert len(snapshot.accounts) == 2


# --------------------------------------------------------------------------------------
# Auth
# --------------------------------------------------------------------------------------


async def test_auth_none_sends_configured_headers_only() -> None:
    recorder = Recorder()
    await validate(base_config(), None, transport=recorder.transport())
    assert recorder.headers("x-client") == ["simplified-iam"]
    assert recorder.headers("authorization") == [None]


async def test_auth_bearer_sends_authorization_header() -> None:
    recorder = Recorder()
    result = await validate(
        base_config(auth={"type": "bearer"}), SECRET, transport=recorder.transport()
    )
    assert recorder.headers("authorization") == [f"Bearer {SECRET}"]
    assert result["ok"] is True
    assert result["sample_count"] == 2


async def test_auth_api_key_uses_configured_header() -> None:
    recorder = Recorder()
    await validate(
        base_config(auth={"type": "api_key", "header_name": "X-API-Key"}),
        SECRET,
        transport=recorder.transport(),
    )
    assert recorder.headers("x-api-key") == [SECRET]
    assert recorder.headers("authorization") == [None]


async def test_auth_basic_sends_http_basic() -> None:
    recorder = Recorder()
    await validate(
        base_config(auth={"type": "basic", "username": "svc"}),
        SECRET,
        transport=recorder.transport(),
    )
    header = recorder.headers("authorization")[0] or ""
    assert header.startswith("Basic ")
    assert base64.b64decode(header.split(" ", 1)[1]).decode() == f"svc:{SECRET}"


def token_handler(requests: list[httpx.Request]) -> Any:
    """Serve the token endpoint and record the account requests."""

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if str(request.url) == TOKEN_URL:
            return httpx.Response(200, json={"access_token": "tok-1", "expires_in": 3600})
        return httpx.Response(200, json=page(USERS[:1]))

    return handle


async def test_oauth2_fetches_a_token_and_sends_it_as_bearer() -> None:
    requests: list[httpx.Request] = []
    result = await validate(
        oauth_config(), SECRET, transport=httpx.MockTransport(token_handler(requests))
    )
    assert result["ok"] is True
    assert [str(request.url) for request in requests] == [TOKEN_URL, f"{BASE}/v1/users"]
    form = dict(pair.split("=", 1) for pair in requests[0].content.decode().split("&"))
    assert form["grant_type"] == "client_credentials"
    assert form["client_id"] == "client-1"
    assert form["scope"] == "read%3Ausers"  # form-urlencoded
    assert requests[1].headers["authorization"] == "Bearer tok-1"


async def test_oauth2_caches_the_token_across_pages() -> None:
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        if str(request.url) == TOKEN_URL:
            requests.append(request)
            return httpx.Response(200, json={"access_token": "tok-1", "expires_in": 3600})
        requests.append(request)
        number = int(request.url.params.get("page", 1))
        return httpx.Response(200, json=page(USERS[:2] if number == 1 else []))

    config = oauth_config()
    config["pagination"] = {
        "type": "limit_offset",
        "page_size": 2,
        "limit_param": "per_page",
        "offset_param": "page",
        "offset_unit": "pages",
    }
    snapshot = await fetch(config, SECRET, transport=httpx.MockTransport(handle))
    assert snapshot.pages == 2
    assert sum(1 for request in requests if str(request.url) == TOKEN_URL) == 1


async def test_oauth2_refreshes_token_once_on_401() -> None:
    token_calls = 0
    user_calls = 0

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal token_calls, user_calls
        if str(request.url) == TOKEN_URL:
            token_calls += 1
            return httpx.Response(
                200, json={"access_token": f"tok-{token_calls}", "expires_in": 3600}
            )
        user_calls += 1
        if request.headers.get("authorization") == "Bearer tok-1":
            return httpx.Response(401, json={"message": "expired"})
        return httpx.Response(200, json=page(USERS[:1]))

    snapshot = await fetch(oauth_config(), SECRET, transport=httpx.MockTransport(handle))
    assert len(snapshot.accounts) == 1
    assert token_calls == 2 and user_calls == 2


async def test_oauth2_rejects_a_bad_client_secret() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "invalid_client"})

    with pytest.raises(WebApiConnectorError, match="Authentication failed"):
        await validate(oauth_config(), "wrong-secret", transport=httpx.MockTransport(handle))


async def test_oauth2_requires_a_secret() -> None:
    with pytest.raises(WebApiConnectorError, match="client secret is required"):
        await validate(
            oauth_config(), None, transport=httpx.MockTransport(lambda request: httpx.Response(200))
        )


async def test_oauth2_token_request_is_form_urlencoded() -> None:
    requests: list[httpx.Request] = []
    await validate(
        oauth_config(scope="read:users"),
        SECRET,
        transport=httpx.MockTransport(token_handler(requests)),
    )
    assert requests[0].headers["content-type"].startswith("application/x-www-form-urlencoded")
    body = requests[0].content.decode()
    assert "grant_type=client_credentials" in body
    assert f"client_secret={SECRET}" in body


# --------------------------------------------------------------------------------------
# Pagination
# --------------------------------------------------------------------------------------


async def test_pagination_none_is_a_single_request() -> None:
    recorder = Recorder()
    snapshot = await fetch(base_config(), None, transport=recorder.transport())
    assert snapshot.pages == 1
    assert len(recorder.requests) == 1
    assert len(snapshot.accounts) == 2


async def test_pagination_limit_offset_pages_stops_on_empty_page() -> None:
    recorder = Recorder()
    pages = [USERS[0:2], USERS[2:4]]

    def handle(request: httpx.Request) -> httpx.Response:
        number = int(request.url.params.get("page", 1))
        return httpx.Response(200, json=page(pages[number - 1] if number <= len(pages) else []))

    recorder.handler = handle
    config = base_config(
        pagination={
            "type": "limit_offset",
            "page_size": 2,
            "limit_param": "per_page",
            "offset_param": "page",
            "offset_unit": "pages",
        }
    )
    snapshot = await fetch(config, None, transport=recorder.transport())
    # Page 2 is full, page 3 comes back empty → the empty page is what stops the loop.
    assert snapshot.pages == 3
    assert [str(request.url) for request in recorder.requests] == [
        "https://api.example.com/v1/users?per_page=2&page=1",
        "https://api.example.com/v1/users?per_page=2&page=2",
        "https://api.example.com/v1/users?per_page=2&page=3",
    ]
    assert len(snapshot.accounts) == 4


async def test_pagination_limit_offset_stops_on_a_short_page() -> None:
    recorder = Recorder()
    pages = [USERS[0:2], USERS[2:3]]  # page 2 has 1 record < page_size

    def handle(request: httpx.Request) -> httpx.Response:
        number = int(request.url.params.get("page", 1))
        return httpx.Response(200, json=page(pages[number - 1]))

    recorder.handler = handle
    config = base_config(
        pagination={
            "type": "limit_offset",
            "page_size": 2,
            "limit_param": "per_page",
            "offset_param": "page",
            "offset_unit": "pages",
        }
    )
    snapshot = await fetch(config, None, transport=recorder.transport())
    assert snapshot.pages == 2
    assert len(snapshot.accounts) == 3


async def test_pagination_limit_offset_records_uses_record_offsets() -> None:
    recorder = Recorder()
    recorder.handler = lambda request: httpx.Response(
        200, json=page(USERS[:2] if request.url.params.get("offset") == "0" else [])
    )
    config = base_config(
        pagination={
            "type": "limit_offset",
            "page_size": 2,
            "limit_param": "limit",
            "offset_param": "offset",
        }
    )
    snapshot = await fetch(config, None, transport=recorder.transport())
    assert [str(request.url) for request in recorder.requests] == [
        "https://api.example.com/v1/users?limit=2&offset=0",
        "https://api.example.com/v1/users?limit=2&offset=2",
    ]
    assert snapshot.pages == 2 and len(snapshot.accounts) == 2


async def test_pagination_limit_offset_stops_on_empty_page() -> None:
    recorder = Recorder()
    recorder.handler = lambda request: httpx.Response(
        200, json=page(USERS[:2] if request.url.params.get("offset") == "0" else [])
    )
    config = base_config(
        pagination={
            "type": "limit_offset",
            "page_size": 2,
            "limit_param": "limit",
            "offset_param": "offset",
        }
    )
    snapshot = await fetch(config, None, transport=recorder.transport())
    assert snapshot.pages == 2 and len(snapshot.accounts) == 2


async def test_pagination_max_pages_guard() -> None:
    recorder = Recorder()
    # Every page is full, so only max_pages can stop the loop.
    recorder.handler = lambda request: httpx.Response(200, json=page(USERS[:2]))
    config = base_config(
        max_pages=3,
        pagination={
            "type": "limit_offset",
            "page_size": 2,
            "limit_param": "per_page",
            "offset_param": "page",
            "offset_unit": "pages",
        },
    )
    snapshot = await fetch(config, None, transport=recorder.transport())
    assert snapshot.pages == 3
    assert len(recorder.requests) == 3


async def test_pagination_cursor_follows_cursor_param() -> None:
    recorder = Recorder()

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("cursor") is None:
            return httpx.Response(200, json=page(USERS[:2], meta={"next_cursor": "c2"}))
        return httpx.Response(200, json=page(USERS[2:4], meta={"next_cursor": None}))

    recorder.handler = handle
    config = base_config(
        pagination={"type": "cursor", "cursor_param": "cursor", "cursor_path": "meta.next_cursor"}
    )
    snapshot = await fetch(config, None, transport=recorder.transport())
    assert snapshot.pages == 2
    assert [request.url.params.get("cursor") for request in recorder.requests] == [None, "c2"]
    assert len(snapshot.accounts) == 4


async def test_pagination_cursor_stops_when_cursor_path_is_absent() -> None:
    recorder = Recorder()
    recorder.handler = lambda request: httpx.Response(200, json=page(USERS[:2]))
    config = base_config(
        pagination={"type": "cursor", "cursor_param": "cursor", "cursor_path": "meta.next"}
    )
    snapshot = await fetch(config, None, transport=recorder.transport())
    assert snapshot.pages == 1 and len(snapshot.accounts) == 2


async def test_pagination_next_link_follows_absolute_urls() -> None:
    recorder = Recorder()
    config = base_config(pagination={"type": "next_link", "next_link_path": "meta.next"})

    def handle(request: httpx.Request) -> httpx.Response:
        if str(request.url) == f"{BASE}/v1/users":
            return httpx.Response(
                200, json=page(USERS[:2], meta={"next": f"{BASE}/v1/users?page=2"})
            )
        return httpx.Response(200, json=page(USERS[2:4], meta={"next": None}))

    recorder.handler = handle
    snapshot = await fetch(config, None, transport=recorder.transport())
    assert snapshot.pages == 2
    assert recorder.urls() == [f"{BASE}/v1/users", f"{BASE}/v1/users?page=2"]
    assert len(snapshot.accounts) == 4


async def test_pagination_next_link_accepts_relative_links() -> None:
    recorder = Recorder()
    config = base_config(pagination={"type": "next_link", "next_link_path": "meta.next"})

    def handle(request: httpx.Request) -> httpx.Response:
        if str(request.url) == f"{BASE}/v1/users":
            return httpx.Response(200, json=page(USERS[:2], meta={"next": "/v1/users?page=2"}))
        return httpx.Response(200, json=page(USERS[2:4], meta={"next": None}))

    recorder.handler = handle
    snapshot = await fetch(config, None, transport=recorder.transport())
    assert snapshot.pages == 2
    assert recorder.urls()[1] == f"{BASE}/v1/users?page=2"


async def test_pagination_next_link_refuses_a_host_hop(resolves_to) -> None:
    resolves_to("8.8.8.8")
    recorder = Recorder()
    config = base_config(pagination={"type": "next_link", "next_link_path": "meta.next"})
    recorder.handler = lambda request: httpx.Response(
        200, json=page(USERS[:2], meta={"next": "https://evil.example.net/v1/users"})
    )
    with pytest.raises(WebApiConnectorError, match="not allowed"):
        await fetch(config, None, transport=recorder.transport())


async def test_pagination_next_link_allows_an_extra_configured_host(resolves_to) -> None:
    resolves_to("8.8.8.8")
    recorder = Recorder()
    config = base_config(
        allowed_hosts=["evil.example.net"],
        pagination={"type": "next_link", "next_link_path": "meta.next"},
    )

    def handle(request: httpx.Request) -> httpx.Response:
        if str(request.url) == f"{BASE}/v1/users":
            return httpx.Response(
                200, json=page(USERS[:2], meta={"next": "https://evil.example.net/v1/users"})
            )
        return httpx.Response(200, json=page(USERS[2:4], meta={"next": None}))

    recorder.handler = handle
    snapshot = await fetch(config, None, transport=recorder.transport())
    assert snapshot.pages == 2 and len(snapshot.accounts) == 4


async def test_pagination_next_link_refuses_a_looping_link() -> None:
    recorder = Recorder()
    config = base_config(pagination={"type": "next_link", "next_link_path": "meta.next"})
    recorder.handler = lambda request: httpx.Response(
        200, json=page(USERS[:2], meta={"next": f"{BASE}/v1/users"})
    )
    with pytest.raises(WebApiConnectorError, match="does not terminate"):
        await fetch(config, None, transport=recorder.transport())


async def test_pagination_malformed_next_link_is_reported() -> None:
    recorder = Recorder()
    config = base_config(pagination={"type": "next_link", "next_link_path": "meta.next"})
    recorder.handler = lambda request: httpx.Response(
        200, json=page(USERS[:2], meta={"next": "https://"})
    )
    with pytest.raises(OutboundURLBlocked):
        await fetch(config, None, transport=recorder.transport())


# --------------------------------------------------------------------------------------
# Entitlements
# --------------------------------------------------------------------------------------


async def test_entitlements_endpoint_catalog_is_merged_with_account_memberships() -> None:
    recorder = Recorder()

    def handle(request: httpx.Request) -> httpx.Response:
        if "/v1/roles" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"name": "admins", "description": "Administrators", "kind": "role"},
                        {"name": "developers", "description": "Developers"},
                    ]
                },
            )
        return httpx.Response(200, json=page(USERS[:2]))

    recorder.handler = handle
    config = base_config(
        entitlements={
            "mode": "endpoint",
            "field": "roles",
            "separator": "|",
            "endpoint": "/v1/roles",
            "record_path": "data",
            "name_field": "name",
            "description_field": "description",
            "type_field": "kind",
            "type": "role",
        }
    )
    snapshot = await fetch(config, None, transport=recorder.transport())
    assert [entry["name"] for entry in snapshot.entitlements] == ["admins", "developers"]
    assert snapshot.entitlements[0]["description"] == "Administrators"
    assert snapshot.entitlements[0]["entitlement_type"] == "role"
    assert snapshot.entitlements[1]["entitlement_type"] == "role"  # type_field absent → default
    assert snapshot.entitlement_pages == 1
    assert snapshot.accounts[0].entitlements == ["admins", "developers"]
    assert recorder.urls() == [f"{BASE}/v1/users", f"{BASE}/v1/roles"]


async def test_entitlement_catalog_pages_are_fetched() -> None:
    recorder = Recorder()
    config = base_config(
        pagination={
            "type": "limit_offset",
            "page_size": 1,
            "limit_param": "per_page",
            "offset_param": "page",
            "offset_unit": "pages",
        },
        entitlements={
            "mode": "endpoint",
            "field": "roles",
            "endpoint": "/v1/roles",
            "record_path": "data",
            "name_field": "name",
        },
    )
    pages = [[{"name": "admins"}], [{"name": "developers"}], []]

    def handle(request: httpx.Request) -> httpx.Response:
        if "/v1/roles" in str(request.url):
            number = int(request.url.params.get("page", 1))
            return httpx.Response(200, json={"data": pages[number - 1]})
        return httpx.Response(200, json=page(USERS[:1]))

    recorder.handler = handle
    snapshot = await fetch(config, None, transport=recorder.transport())
    assert snapshot.entitlement_pages == 3
    assert [entry["name"] for entry in snapshot.entitlements] == ["admins", "developers"]


def test_entitlements_endpoint_without_field_or_endpoint_is_rejected() -> None:
    with pytest.raises(ValidationError, match="entitlements.field"):
        WebApiConfig.model_validate(
            {
                **base_config(),
                "entitlements": {"mode": "endpoint", "endpoint": "/v1/roles"},
            }
        )
    with pytest.raises(ValidationError, match="needs an endpoint"):
        WebApiConfig.model_validate(
            {**base_config(), "entitlements": {"mode": "endpoint", "field": "roles"}}
        )


async def test_entitlements_can_be_disabled() -> None:
    config = base_config(entitlements=None)
    snapshot = await fetch(config, None, transport=StaticTransport(page(USERS[:1])))
    assert snapshot.accounts[0].entitlements == []


# --------------------------------------------------------------------------------------
# Errors
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "expect"),
    [
        (401, "Authentication failed"),
        (403, "Authentication failed"),
        (404, "Endpoint not found"),
        (429, "throttling"),
        (500, "HTTP 500"),
    ],
)
async def test_validate_maps_http_errors(status: int, expect: str) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={"message": "boom"})

    with pytest.raises(WebApiConnectorError, match=expect):
        await validate(base_config(), None, transport=httpx.MockTransport(handle))


async def test_validate_reports_a_connection_refusal() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(WebApiConnectorError, match="Could not reach the API"):
        await validate(base_config(), None, transport=httpx.MockTransport(handle))


async def test_validate_reports_a_timeout() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("too slow", request=request)

    with pytest.raises(WebApiConnectorError, match="timed out"):
        await validate(base_config(), None, transport=httpx.MockTransport(handle))


async def test_validate_reports_a_json_parse_error() -> None:
    with pytest.raises(WebApiConnectorError, match="non-JSON"):
        await validate(
            base_config(),
            None,
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, text="<html>nope</html>")
            ),
        )


async def test_validate_reports_a_missing_record_path() -> None:
    with pytest.raises(WebApiConnectorError, match="not found"):
        await validate(
            base_config(),
            None,
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json={"data": {"other": []}})
            ),
        )


async def test_validate_reports_a_record_path_that_is_not_an_array() -> None:
    with pytest.raises(WebApiConnectorError, match="did not resolve to an array"):
        await validate(
            base_config(),
            None,
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json={"data": {"items": {"a": 1}}})
            ),
        )


async def test_error_messages_never_contain_the_secret() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"message": f"bad token {SECRET}"})

    with pytest.raises(WebApiConnectorError) as excinfo:
        await validate(
            base_config(auth={"type": "bearer"}), SECRET, transport=httpx.MockTransport(handle)
        )
    assert SECRET not in str(excinfo.value)
    assert "***" in str(excinfo.value)


async def test_response_size_cap_is_enforced() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"{}", headers={"content-length": str(60 * 1024 * 1024)})

    with pytest.raises(WebApiConnectorError, match="50 MB limit"):
        await validate(base_config(), None, transport=httpx.MockTransport(handle))


async def test_preview_returns_the_first_ten_mapped_records() -> None:
    many = [user(f"u{i}") for i in range(25)]
    result = await preview(base_config(), None, transport=StaticTransport(page(many)))
    assert result.ok is True
    assert result.total_seen == 25
    assert result.sample_count == 10
    assert result.records[0].native_id == "u0"


async def test_preview_reports_skipped_records_with_reasons() -> None:
    records = [user("u1"), {"login": "no-id"}, user("u2")]
    result = await preview(base_config(), None, transport=StaticTransport(page(records)))
    assert result.ok is True
    assert result.skipped == 1
    assert result.skipped_reasons and "row 1" in result.skipped_reasons[0]
    assert [record.native_id for record in result.records] == ["u1", "u2"]


async def test_preview_failure_is_a_payload_not_an_exception() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={})

    result = await preview(base_config(), None, transport=httpx.MockTransport(handle))
    assert result.ok is False
    assert "Endpoint not found" in result.message
    assert result.records == []


# --------------------------------------------------------------------------------------
# SSRF guard
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "address",
    ["127.0.0.1", "10.0.0.1", "192.168.1.1", "169.254.169.254", "100.64.0.1", "::1", "fd00::1"],
)
async def test_ssrf_private_and_loopback_base_urls_are_blocked(resolves_to, address: str) -> None:
    resolves_to(address, allow_private=False)
    with pytest.raises(OutboundURLBlocked):
        await validate(
            base_config(),
            None,
            transport=httpx.MockTransport(lambda request: httpx.Response(200)),
        )


async def test_ssrf_plain_http_is_refused_by_default(resolves_to) -> None:
    resolves_to("8.8.8.8", allow_private=False)
    config = base_config(base_url="http://api.example.com")
    with pytest.raises(OutboundURLBlocked, match="must use https"):
        await validate(
            config,
            None,
            transport=httpx.MockTransport(lambda request: httpx.Response(200)),
        )


async def test_ssrf_allow_private_urls_escape_hatch(resolves_to) -> None:
    resolves_to("10.0.0.5", allow_private=True)
    config = base_config(base_url="http://demo-api:8080")
    result = await validate(config, None, transport=StaticTransport(page(USERS[:1])))
    assert result["ok"] is True


async def test_ssrf_oauth2_token_url_is_guarded(resolves_to) -> None:
    resolves_to("127.0.0.1", allow_private=False)
    config = oauth_config(token_url="https://evil.example.com/token")
    with pytest.raises(OutboundURLBlocked):
        await validate(
            config, SECRET, transport=httpx.MockTransport(lambda request: httpx.Response(200))
        )


async def test_ssrf_next_link_to_a_private_address_is_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(net, "get_settings", lambda: _settings(allow_private=False))
    monkeypatch.setattr(
        net,
        "_resolve_all",
        lambda host: ("127.0.0.1",) if host == "internal.example.com" else ("8.8.8.8",),
    )
    recorder = Recorder()
    config = base_config(
        allowed_hosts=["internal.example.com"],
        pagination={"type": "next_link", "next_link_path": "meta.next"},
    )
    recorder.handler = lambda request: httpx.Response(
        200, json=page(USERS[:2], meta={"next": "https://internal.example.com/v1/users"})
    )
    with pytest.raises(OutboundURLBlocked):
        await fetch(config, None, transport=recorder.transport())


async def test_cross_host_redirect_is_refused(resolves_to) -> None:
    resolves_to("8.8.8.8", allow_private=False)
    recorder = Recorder()

    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "https://other.example.net/v1/users"})

    recorder.handler = handle
    with pytest.raises(WebApiConnectorError, match="not allowed"):
        await fetch(base_config(), None, transport=recorder.transport())
    assert len(recorder.requests) == 1


async def test_same_host_redirect_is_followed(resolves_to) -> None:
    resolves_to("8.8.8.8", allow_private=False)
    recorder = Recorder()

    def handle(request: httpx.Request) -> httpx.Response:
        if str(request.url) == f"{BASE}/v1/users":
            return httpx.Response(302, headers={"location": "/v2/users"})
        return httpx.Response(200, json=page(USERS[:2]))

    recorder.handler = handle
    snapshot = await fetch(base_config(), None, transport=recorder.transport())
    assert [str(request.url) for request in recorder.requests] == [
        f"{BASE}/v1/users",
        f"{BASE}/v2/users",
    ]
    assert len(snapshot.accounts) == 2


async def test_redirect_loop_is_capped(resolves_to) -> None:
    resolves_to("8.8.8.8", allow_private=False)
    recorder = Recorder()
    recorder.handler = lambda request: httpx.Response(302, headers={"location": f"{BASE}/v1/users"})
    with pytest.raises(WebApiConnectorError, match="redirected more than"):
        await fetch(base_config(), None, transport=recorder.transport())
    assert len(recorder.requests) == 6


# --------------------------------------------------------------------------------------
# Registry integration
# --------------------------------------------------------------------------------------


async def test_registry_validates_and_fetches_web_api(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(web_api, "TRANSPORT_OVERRIDE", StaticTransport(page(USERS[:2])))
    result = await connector_test_connection("web_api", base_config(), None)
    assert result["ok"] is True


def test_registry_rejects_an_invalid_web_api_config() -> None:
    with pytest.raises(ConnectorError, match="field_map must map native_id"):
        validate_config("web_api", base_config(accounts={"field_map": {"email": "email"}}))


async def test_fetch_snapshot_returns_web_api_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(web_api, "TRANSPORT_OVERRIDE", StaticTransport(page(USERS[:2])))
    payload = await fetch_snapshot("web_api", base_config(), None)
    assert payload["pages"] == 1
    assert len(payload["accounts"]) == 2
    assert payload["entitlement_pages"] == 0


def test_connector_config_dump_never_contains_a_secret() -> None:
    config = WebApiConfig.model_validate(base_config(auth={"type": "bearer"}))
    dumped = json.dumps(config.model_dump())
    assert SECRET not in dumped
    assert "s3cr3t" not in dumped
    # The only "token"-shaped key allowed in a config is the OAuth2 token *URL*.
    assert set(config.model_dump()["auth"]) <= {
        "type",
        "username",
        "header_name",
        "token_url",
        "client_id",
        "scope",
        "audience",
    }


# --------------------------------------------------------------------------------------
# OData next-link paging (SAP SuccessFactors OData v2 ``d.__next``; OData v4 ``@odata.nextLink``)
# --------------------------------------------------------------------------------------


def odata_v2(records: list[dict[str, Any]], next_link: str | None) -> dict[str, Any]:
    body: dict[str, Any] = {"d": {"results": records}}
    if next_link:
        body["d"]["__next"] = next_link
    return body


async def test_pagination_odata_next_link_follows_v2_dunder_next() -> None:
    recorder = Recorder()
    config = base_config(
        accounts={
            **base_config()["accounts"],
            "record_path": "d.results",
            "field_map": {
                "native_id": "userId",
                "account_name": "username",
                "email": "email",
                "display_name": "defaultFullName",
            },
        },
        pagination={"type": "odata_next_link"},
    )

    def handle(request: httpx.Request) -> httpx.Response:
        if "paging" not in str(request.url):
            return httpx.Response(
                200,
                json=odata_v2(
                    [
                        {
                            "userId": "u1",
                            "username": "ada",
                            "email": "ada@example.com",
                            "defaultFullName": "Ada",
                        }
                    ],
                    f"{BASE}/v1/users?paging=2",
                ),
            )
        return httpx.Response(
            200,
            json=odata_v2(
                [
                    {
                        "userId": "u2",
                        "username": "bob",
                        "email": "bob@example.com",
                        "defaultFullName": "Bob",
                    }
                ],
                None,
            ),
        )

    recorder.handler = handle
    snapshot = await fetch(config, None, transport=recorder.transport())
    assert snapshot.pages == 2
    assert recorder.urls() == [f"{BASE}/v1/users", f"{BASE}/v1/users?paging=2"]
    assert [record.native_id for record in snapshot.accounts] == ["u1", "u2"]


async def test_pagination_odata_next_link_accepts_v4_odata_next_link() -> None:
    recorder = Recorder()
    config = base_config(pagination={"type": "odata_next_link"})

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("$skiptoken"):
            return httpx.Response(200, json={"value": USERS[:1], **page(USERS[:1])})
        return httpx.Response(
            200, json={**page(USERS[:2]), "@odata.nextLink": f"{BASE}/v1/users?$skiptoken=2"}
        )

    recorder.handler = handle
    snapshot = await fetch(config, None, transport=recorder.transport())
    assert snapshot.pages == 2 and len(snapshot.accounts) == 3
    assert "$skiptoken=2" in recorder.urls()[1]


async def test_pagination_odata_next_link_inherits_the_host_and_loop_guards(resolves_to) -> None:
    resolves_to("8.8.8.8")
    recorder = Recorder()
    config = base_config(pagination={"type": "odata_next_link"})
    recorder.handler = lambda request: httpx.Response(
        200, json={**page(USERS[:2]), "d": {"__next": "https://evil.example.net/v1/users"}}
    )
    with pytest.raises(WebApiConnectorError, match="not allowed"):
        await fetch(config, None, transport=recorder.transport())

    recorder = Recorder()
    recorder.handler = lambda request: httpx.Response(
        200, json={**page(USERS[:2]), "@odata.nextLink": f"{BASE}/v1/users"}
    )
    with pytest.raises(WebApiConnectorError, match="does not terminate"):
        await fetch(config, None, transport=recorder.transport())


def test_odata_next_link_paths_cover_v2_and_v4() -> None:
    pagination = WebApiPagination.model_validate({"type": "odata_next_link"})
    assert pagination.odata_next_link_paths == ("d.__next", "@odata.nextLink", "__next")
