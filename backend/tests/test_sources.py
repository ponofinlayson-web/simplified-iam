"""API-level tests for sources: CRUD, secrets, upload, sync, guard, RBAC."""

from __future__ import annotations

import pytest
from httpx import AsyncClient

pytestmark = pytest.mark.asyncio


def _csv(rows: list[tuple[str, str, str, str]]) -> str:
    body = "id,name,email,groups\n" + "\n".join(",".join(row) for row in rows)
    return body


@pytest.fixture
def source_payload() -> dict:
    return {
        "name": "Employees",
        "description": "HR feed",
        "source_type": "delimited_file",
        "is_authoritative": True,
        "connector_config": {
            "delimiter": ",",
            "has_header": True,
            "encoding": "utf-8",
            "skip_lines": 0,
            "comment_char": "#",
            "multi_value_sep": ";",
            "columns": ["id", "name", "email", "groups"],
            "mapping": {
                "native_id": "id",
                "account_name": "name",
                "display_name": "name",
                "email": "email",
                "entitlements": ["groups"],
            },
        },
        "correlation_config": [
            {"account_attr": "email", "identity_attr": "email", "ignore_case": True}
        ],
        "delete_guard_percent": 10,
    }


async def create_source(ac: AsyncClient, payload: dict) -> dict:
    response = await ac.post("/api/sources", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def upload(ac: AsyncClient, source_id: int, filename: str, content: str) -> dict:
    response = await ac.post(
        f"/api/sources/{source_id}/upload",
        files={"file": (filename, content.encode(), "text/csv")},
    )
    assert response.status_code == 202, response.text
    return response.json()


async def test_create_and_list_source(admin_client: AsyncClient, source_payload: dict):
    created = await create_source(admin_client, source_payload)
    assert created["name"] == "Employees"
    assert created["source_type"] == "delimited_file"
    assert created["has_secret"] is False
    assert "connector_secret" not in created

    listed = await admin_client.get("/api/sources")
    assert listed.status_code == 200
    body = listed.json()
    assert body["total"] == 1
    assert body["items"][0]["id"] == created["id"]


async def test_authoritative_source_gets_identity_profile(
    admin_client: AsyncClient, source_payload: dict
):
    created = await create_source(admin_client, source_payload)
    assert created["identity_profile_id"] is not None
    profiles = await admin_client.get("/api/identity-profiles")
    assert profiles.status_code == 200
    assert profiles.json()[0]["source_id"] == created["id"]


async def test_source_name_must_be_unique(admin_client: AsyncClient, source_payload: dict):
    await create_source(admin_client, source_payload)
    response = await admin_client.post("/api/sources", json=source_payload)
    assert response.status_code == 409


async def test_invalid_connector_config_rejected(admin_client: AsyncClient, source_payload: dict):
    payload = {**source_payload, "connector_config": {"delimiter": "::", "mapping": {}}}
    response = await admin_client.post("/api/sources", json=payload)
    assert response.status_code == 422


async def test_unsupported_source_type_rejected(admin_client: AsyncClient, source_payload: dict):
    payload = {**source_payload, "source_type": "ldap", "connector_config": {}}
    response = await admin_client.post("/api/sources", json=payload)
    assert response.status_code == 422


async def test_secret_is_write_only(admin_client: AsyncClient, source_payload: dict):
    payload = {**source_payload, "name": "WithSecret", "connector_secret": "top-secret"}
    created = await create_source(admin_client, payload)
    assert created["has_secret"] is True
    assert "top-secret" not in str(created)
    fetched = await admin_client.get(f"/api/sources/{created['id']}")
    assert "top-secret" not in fetched.text


async def test_update_source_and_audit(admin_client: AsyncClient, source_payload: dict):
    created = await create_source(admin_client, source_payload)
    response = await admin_client.put(
        f"/api/sources/{created['id']}", json={"description": "Updated description"}
    )
    assert response.status_code == 200
    assert response.json()["description"] == "Updated description"
    audit = await admin_client.get("/api/audit", params={"entity_type": "source"})
    assert audit.status_code == 200
    assert any(item["action"] == "source.update" for item in audit.json()["items"])


async def test_delete_source(admin_client: AsyncClient, source_payload: dict):
    created = await create_source(admin_client, source_payload)
    response = await admin_client.delete(f"/api/sources/{created['id']}")
    assert response.status_code == 204
    response = await admin_client.get(f"/api/sources/{created['id']}")
    assert response.status_code == 404


async def test_test_connection_endpoint(admin_client: AsyncClient, source_payload: dict):
    created = await create_source(admin_client, source_payload)
    response = await admin_client.post(f"/api/sources/{created['id']}/test")
    assert response.status_code == 200
    assert response.json()["ok"] is True


async def test_preview_maps_rows(admin_client: AsyncClient, source_payload: dict):
    created = await create_source(admin_client, source_payload)
    content = _csv(
        [
            ("1", "Alice", "alice@example.com", "admins;devs"),
            ("2", "Bob", "bob@example.com", "devs"),
        ]
    )
    response = await admin_client.post(
        f"/api/sources/{created['id']}/preview",
        files={"file": ("employees.csv", content.encode(), "text/csv")},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["row_count"] == 2
    assert body["columns"] == ["id", "name", "email", "groups"]
    assert body["preview"][0]["native_id"] == "1"
    assert body["preview"][0]["entitlements"] == ["admins", "devs"]


async def test_upload_creates_accounts_entitlements_and_identities(
    admin_client: AsyncClient, source_payload: dict
):
    created = await create_source(admin_client, source_payload)
    content = _csv(
        [
            ("1", "Alice", "alice@example.com", "admins;devs"),
            ("2", "Bob", "bob@example.com", "devs"),
            ("3", "Cara", "cara@example.com", "sales"),
        ]
    )
    result = await upload(admin_client, created["id"], "employees.csv", content)
    assert result["status"] == "success", result
    assert result["stats"]["accounts_seen"] == 3
    assert result["stats"]["accounts_created"] == 3
    assert result["stats"]["entitlements_created"] == 3

    identities = await admin_client.get("/api/identities")
    assert identities.json()["total"] == 3
    entitlements = await admin_client.get("/api/entitlements")
    assert entitlements.json()["total"] == 3
    accounts = await admin_client.get(f"/api/sources/{created['id']}/accounts")
    assert len(accounts.json()) == 3
    assert all(account["identity_id"] is not None for account in accounts.json())


async def test_reupload_flags_missing_accounts_inactive(
    admin_client: AsyncClient, source_payload: dict
):
    created = await create_source(admin_client, source_payload)
    rows = [(str(i), f"User{i}", f"user{i}@example.com", "devs") for i in range(1, 21)]
    await upload(admin_client, created["id"], "employees.csv", _csv(rows))
    trimmed = rows[:17]  # drop 3 of 20 = 15% > 10% guard
    result = await upload(admin_client, created["id"], "employees.csv", _csv(trimmed))
    assert result["status"] == "failed"
    assert "Deletion guard" in result["error"]

    # 3 removed of 20 = 15% trips; use 18 of 20 (10%) for the allowed case
    result = await upload(admin_client, created["id"], "employees.csv", _csv(rows[:18]))
    assert result["status"] == "success", result
    accounts = (await admin_client.get(f"/api/sources/{created['id']}/accounts")).json()
    inactive = [account for account in accounts if not account["is_active"]]
    assert len(inactive) == 2
    assert {account["native_id"] for account in inactive} == {"19", "20"}


async def test_guard_failure_applies_no_changes(admin_client: AsyncClient, source_payload: dict):
    created = await create_source(admin_client, source_payload)
    rows = [(str(i), f"User{i}", f"user{i}@example.com", "devs") for i in range(1, 21)]
    await upload(admin_client, created["id"], "employees.csv", _csv(rows))
    before = (await admin_client.get(f"/api/sources/{created['id']}/accounts")).json()
    assert len(before) == 20
    result = await upload(
        admin_client,
        created["id"],
        "employees.csv",
        _csv([("1", "OnlyOne", "one@example.com", "devs")]),
    )
    assert result["status"] == "failed"
    after = (await admin_client.get(f"/api/sources/{created['id']}/accounts")).json()
    assert len(after) == 20
    assert all(account["is_active"] for account in after)


async def test_sync_endpoint_replays_stored_file(admin_client: AsyncClient, source_payload: dict):
    created = await create_source(admin_client, source_payload)
    await upload(
        admin_client,
        created["id"],
        "employees.csv",
        _csv([("1", "Alice", "alice@example.com", "admins")]),
    )
    response = await admin_client.post(f"/api/sources/{created['id']}/sync")
    assert response.status_code == 202
    assert response.json()["status"] == "success"
    runs = await admin_client.get("/api/syncs", params={"source_id": created["id"]})
    assert runs.json()["total"] == 2


async def test_sync_without_file_reports_error(admin_client: AsyncClient, source_payload: dict):
    created = await create_source(admin_client, source_payload)
    response = await admin_client.post(f"/api/sources/{created['id']}/sync")
    assert response.status_code == 202
    assert response.json()["status"] == "failed"
    assert "No file uploaded" in response.json()["error"]


async def test_upload_rejects_bad_type_and_empty(admin_client: AsyncClient, source_payload: dict):
    created = await create_source(admin_client, source_payload)
    response = await admin_client.post(
        f"/api/sources/{created['id']}/upload",
        files={"file": ("malware.exe", b"MZ", "application/octet-stream")},
    )
    assert response.status_code == 415
    response = await admin_client.post(
        f"/api/sources/{created['id']}/upload",
        files={"file": ("empty.csv", b"", "text/csv")},
    )
    assert response.status_code == 422


async def test_uncorrelated_worklist(admin_client: AsyncClient, source_payload: dict):
    payload = {**source_payload, "is_authoritative": False, "correlation_config": []}
    created = await create_source(admin_client, payload)
    await upload(
        admin_client,
        created["id"],
        "employees.csv",
        _csv([("1", "Alice", "alice@example.com", "admins")]),
    )
    response = await admin_client.get(f"/api/sources/{created['id']}/uncorrelated")
    assert response.status_code == 200
    assert len(response.json()) == 1
    assert response.json()[0]["native_id"] == "1"


async def test_rbac_auditor_cannot_create_source(auditor_client: AsyncClient, source_payload: dict):
    response = await auditor_client.post("/api/sources", json=source_payload)
    assert response.status_code == 403
    listed = await auditor_client.get("/api/sources")
    assert listed.status_code == 200


async def test_rbac_reviewer_cannot_write(reviewer_client: AsyncClient, source_payload: dict):
    assert (await reviewer_client.post("/api/sources", json=source_payload)).status_code == 403
    assert (await reviewer_client.get("/api/users")).status_code == 403
    assert (await reviewer_client.put("/api/settings", json={})).status_code in (403, 422)


async def test_rbac_anonymous_cannot_read(client: AsyncClient):
    assert (await client.get("/api/sources")).status_code == 401
    assert (await client.get("/api/dashboard")).status_code == 401
