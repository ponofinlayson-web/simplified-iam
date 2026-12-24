"""API-level tests for Web API sources: preview endpoint, secrets, sync, RBAC."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from httpx import AsyncClient

import app.services.connectors.web_api as web_api
from app.services.sync_service import run_sync

pytestmark = pytest.mark.asyncio

BASE = "https://api.example.com"
SECRET = "web-api-secret-value"

USERS = [
    {
        "id": "u1",
        "login": "u1@example.com",
        "email": "u1@example.com",
        "name": "User One",
        "enabled": True,
        "roles": "admins|developers",
        "department": {"name": "Engineering"},
    },
    {
        "id": "u2",
        "login": "u2@example.com",
        "email": "u2@example.com",
        "name": "User Two",
        "enabled": True,
        "roles": "developers",
        "department": {"name": "Engineering"},
    },
]


def config(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "base_url": BASE,
        "auth": {"type": "bearer"},
        "headers": {"X-Client": "simplified-iam"},
        "accounts": {
            "endpoint": "/v1/users",
            "method": "GET",
            "request_body": {},
            "record_path": "data.items",
            "field_map": {
                "native_id": "id",
                "account_name": "login",
                "email": "email",
                "display_name": "name",
                "department": "department.name",
                "is_active": "enabled",
            },
        },
        "entitlements": {"mode": "account_field", "field": "roles", "type": "role"},
        "pagination": {"type": "none"},
        "timeout_seconds": 20,
        "max_pages": 10,
    }
    payload.update(overrides)
    return payload


def payload(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "name": "HR SaaS",
        "source_type": "web_api",
        "is_authoritative": False,
        "connector_config": config(),
        "connector_secret": SECRET,
        "correlation_config": [
            {"account_attr": "email", "identity_attr": "email", "ignore_case": True}
        ],
    }
    body.update(overrides)
    return body


@pytest.fixture
def mock_api(monkeypatch: pytest.MonkeyPatch):
    """Point the connector at a canned API and let the guard see a public address."""

    def _apply(
        body: Any = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> list[httpx.Request]:
        requests: list[httpx.Request] = []

        def handle(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            if transport is not None:
                raise AssertionError("unused")
            return httpx.Response(200, json=body or {"data": {"items": USERS}})

        from app.core import net

        monkeypatch.setattr(net, "_resolve_all", lambda host: ("8.8.8.8",))
        net.clear_resolution_cache()
        monkeypatch.setattr(web_api, "TRANSPORT_OVERRIDE", httpx.MockTransport(handle))
        return requests

    return _apply


async def test_web_api_source_can_be_created_and_masked(
    admin_client: AsyncClient, mock_api
) -> None:
    response = await admin_client.post("/api/sources", json=payload())
    assert response.status_code == 201, response.text
    created = response.json()
    assert created["source_type"] == "web_api"
    assert created["has_secret"] is True
    assert "connector_secret" not in created
    assert SECRET not in json.dumps(created)


async def test_web_api_preview_maps_rows_before_creation(
    admin_client: AsyncClient, mock_api
) -> None:
    requests = mock_api()
    response = await admin_client.post(
        "/api/sources/web-api/preview",
        json={"connector_config": config(), "connector_secret": SECRET},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["status_code"] == 200
    assert body["sample_count"] == 2
    assert body["total_seen"] == 2
    assert [row["native_id"] for row in body["records"]] == ["u1", "u2"]
    assert body["records"][0]["entitlements"] == ["admins", "developers"]
    assert body["records"][0]["department"] == "Engineering"
    assert body["skipped"] == 0
    assert body["latency_ms"] >= 0
    # The secret is used for the request but never echoed.
    assert SECRET not in json.dumps(body)
    assert requests[0].headers["authorization"] == f"Bearer {SECRET}"


async def test_web_api_preview_reports_skipped_records(admin_client: AsyncClient, mock_api) -> None:
    records = [USERS[0], {"login": "no-id"}, USERS[1]]
    mock_api({"data": {"items": records}})
    response = await admin_client.post(
        "/api/sources/web-api/preview",
        json={"connector_config": config()},
    )
    body = response.json()
    assert body["ok"] is True
    assert body["skipped"] == 1
    assert body["skipped_reasons"]
    assert [row["native_id"] for row in body["records"]] == ["u1", "u2"]


async def test_web_api_preview_surfaces_errors_as_a_failed_payload(
    admin_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core import net

    monkeypatch.setattr(net, "_resolve_all", lambda host: ("8.8.8.8",))
    net.clear_resolution_cache()
    monkeypatch.setattr(
        web_api,
        "TRANSPORT_OVERRIDE",
        httpx.MockTransport(lambda request: httpx.Response(404, json={"message": "nope"})),
    )
    response = await admin_client.post(
        "/api/sources/web-api/preview",
        json={"connector_config": config(), "connector_secret": SECRET},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert "Endpoint not found" in body["message"]


async def test_web_api_preview_rejects_an_invalid_config(admin_client: AsyncClient) -> None:
    bad = config()
    bad["accounts"]["field_map"] = {"email": "email"}
    response = await admin_client.post(
        "/api/sources/web-api/preview", json={"connector_config": bad}
    )
    assert response.status_code == 422
    assert "field_map must map native_id" in response.json()["detail"]


async def test_web_api_preview_refuses_a_private_target(
    admin_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core import net

    monkeypatch.setattr(net, "_resolve_all", lambda host: ("127.0.0.1",))
    net.clear_resolution_cache()
    called = False

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, json={"data": {"items": USERS}})

    monkeypatch.setattr(web_api, "TRANSPORT_OVERRIDE", httpx.MockTransport(handle))
    response = await admin_client.post(
        "/api/sources/web-api/preview",
        json={"connector_config": config(), "connector_secret": SECRET},
    )
    assert response.status_code == 200
    assert response.json()["ok"] is False
    assert "private or non-routable" in response.json()["message"]
    assert called is False


async def test_web_api_preview_is_admin_only(
    auditor_client: AsyncClient, reviewer_client: AsyncClient, mock_api
) -> None:
    for client in (auditor_client, reviewer_client):
        response = await client.post(
            "/api/sources/web-api/preview", json={"connector_config": config()}
        )
        assert response.status_code == 403


async def test_web_api_source_sync_aggregates_accounts_and_entitlements(
    admin_client: AsyncClient, mock_api
) -> None:
    requests = mock_api()
    created = (await admin_client.post("/api/sources", json=payload())).json()
    response = await admin_client.post(f"/api/sources/{created['id']}/sync")
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["status"] == "success", body
    assert body["stats"]["accounts_seen"] == 2
    assert body["stats"]["entitlements_created"] == 2
    assert body["stats"]["entries_skipped"] == 0
    assert body["stats"]["pages_fetched"] == 1
    assert body["stats"]["records_mapped"] == 2

    accounts = (await admin_client.get(f"/api/sources/{created['id']}/accounts")).json()
    assert {account["native_id"] for account in accounts} == {"u1", "u2"}
    assert accounts[0]["entitlements"]

    entitlements = (
        await admin_client.get("/api/entitlements", params={"source_id": created["id"]})
    ).json()
    assert {item["name"] for item in entitlements["items"]} == {"admins", "developers"}
    assert {item["entitlement_type"] for item in entitlements["items"]} == {"role"}

    detail = (await admin_client.get(f"/api/sources/{created['id']}")).json()
    assert detail["account_count"] == 2
    assert detail["entitlement_count"] == 2
    assert detail["has_secret"] is True
    assert SECRET not in json.dumps(detail)
    assert requests[0].headers["authorization"] == f"Bearer {SECRET}"


async def test_web_api_sync_failure_is_recorded(
    admin_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core import net

    monkeypatch.setattr(net, "_resolve_all", lambda host: ("8.8.8.8",))
    net.clear_resolution_cache()
    monkeypatch.setattr(
        web_api,
        "TRANSPORT_OVERRIDE",
        httpx.MockTransport(lambda request: httpx.Response(401, json={})),
    )
    created = (await admin_client.post("/api/sources", json=payload())).json()
    response = await admin_client.post(f"/api/sources/{created['id']}/sync")
    body = response.json()
    assert body["status"] == "failed"
    assert "Authentication failed" in body["error"]

    runs = (await admin_client.get("/api/syncs", params={"source_id": created["id"]})).json()
    assert runs["total"] == 1
    assert runs["items"][0]["status"] == "failed"


async def test_web_api_test_connection_uses_the_stored_secret(
    admin_client: AsyncClient, mock_api
) -> None:
    requests = mock_api()
    created = (await admin_client.post("/api/sources", json=payload())).json()
    response = await admin_client.post(f"/api/sources/{created['id']}/test")
    assert response.status_code == 200, response.text
    assert response.json()["ok"] is True
    assert requests[0].headers["authorization"] == f"Bearer {SECRET}"


async def test_web_api_source_rejects_a_secret_in_the_config(
    admin_client: AsyncClient,
) -> None:
    bad = config()
    bad["auth"] = {"type": "bearer", "token": SECRET}
    response = await admin_client.post("/api/sources", json=payload(connector_config=bad))
    assert response.status_code == 422
    assert SECRET not in response.text


async def test_web_api_source_validation_error_is_actionable(
    admin_client: AsyncClient,
) -> None:
    bad = config()
    bad["pagination"] = {"type": "cursor"}
    response = await admin_client.post("/api/sources", json=payload(connector_config=bad))
    assert response.status_code == 422
    detail = response.json()["detail"]
    messages = " ".join(item["msg"] for item in detail if isinstance(item, dict))
    assert "cursor_param and cursor_path" in messages
    # The rejected input is never echoed back (it may contain a secret).
    assert SECRET not in response.text


async def test_web_api_source_sync_stats_land_in_the_run_row(
    admin_client: AsyncClient, mock_api, db
) -> None:
    mock_api()
    created = (await admin_client.post("/api/sources", json=payload())).json()
    run = await admin_client.post(f"/api/sources/{created['id']}/sync")
    assert run.status_code == 202
    runs = (await admin_client.get("/api/syncs", params={"source_id": created["id"]})).json()
    stats = runs["items"][0]["stats"]
    assert stats["pages_fetched"] == 1
    assert stats["records_mapped"] == 2
    assert "pages_fetched" in runs["items"][0]["logs"][0] or stats["pages_fetched"] == 1


async def test_run_sync_for_web_api_source_records_pages(db, mock_api) -> None:
    """The sync service path (not just the endpoint) carries the page counters."""
    from app.models.source import DataSource

    mock_api()
    source = DataSource(
        name="Direct web api",
        source_type="web_api",
        connector_config=config(),
        connector_secret=SECRET,
        correlation_config=[],
        delete_guard_percent=10,
    )
    db.add(source)
    await db.commit()
    await db.refresh(source)
    run = await run_sync(db, source, trigger="manual", actor="admin")
    assert run.status == "success"
    assert run.stats["accounts_seen"] == 2
    assert run.stats["pages_fetched"] == 1
    assert run.stats["records_mapped"] == 2
    assert any("Web API" in line for line in run.logs)
