"""Identity, entitlement and access-profile API tests."""

from __future__ import annotations

import pytest
from httpx import AsyncClient

pytestmark = pytest.mark.asyncio


@pytest.fixture
def source_payload() -> dict:
    return {
        "name": "Employees",
        "source_type": "delimited_file",
        "is_authoritative": True,
        "connector_config": {
            "delimiter": ",",
            "has_header": True,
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
        "correlation_config": [{"account_attr": "email", "identity_attr": "email"}],
    }


async def seed_source_with_data(ac: AsyncClient) -> dict:
    created = (await ac.post("/api/sources", json=SOURCE_PAYLOAD)).json()
    content = (
        "id,name,email,groups\n1,Alice,alice@example.com,admins;devs\n2,Bob,bob@example.com,devs\n"
    )
    response = await ac.post(
        f"/api/sources/{created['id']}/upload",
        files={"file": ("employees.csv", content.encode(), "text/csv")},
    )
    assert response.status_code == 202, response.text
    return created


SOURCE_PAYLOAD = {
    "name": "Employees",
    "source_type": "delimited_file",
    "is_authoritative": True,
    "connector_config": {
        "delimiter": ",",
        "has_header": True,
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
    "correlation_config": [{"account_attr": "email", "identity_attr": "email"}],
}


async def test_identity_list_and_detail(admin_client: AsyncClient):
    await seed_source_with_data(admin_client)
    response = await admin_client.get("/api/identities")
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 2
    alice = next((item for item in body["items"] if "alice" in item["username"]), None)
    assert alice is not None, body
    assert alice["account_count"] == 1

    detail = await admin_client.get(f"/api/identities/{alice['id']}")
    assert detail.status_code == 200
    assert detail.json()["username"] == alice["username"]

    accounts = await admin_client.get(f"/api/identities/{alice['id']}/accounts")
    assert accounts.status_code == 200
    assert len(accounts.json()) == 1

    entitlements = await admin_client.get(f"/api/identities/{alice['id']}/entitlements")
    assert entitlements.status_code == 200
    assert {item["name"] for item in entitlements.json()} == {"admins", "devs"}


async def test_identity_search_and_filters(admin_client: AsyncClient):
    await seed_source_with_data(admin_client)
    response = await admin_client.get("/api/identities", params={"q": "alice"})
    assert response.json()["total"] == 1
    response = await admin_client.get("/api/identities", params={"lifecycle_state": "terminated"})
    assert response.json()["total"] == 0
    response = await admin_client.get("/api/identities", params={"lifecycle_state": "active"})
    assert response.json()["total"] == 2


async def test_identity_crud(admin_client: AsyncClient):
    created = await admin_client.post(
        "/api/identities",
        json={
            "username": "zeta.person",
            "email": "zeta@example.com",
            "display_name": "Zeta Person",
            "lifecycle_state": "active",
        },
    )
    assert created.status_code == 201, created.text
    identity_id = created.json()["id"]

    duplicate = await admin_client.post("/api/identities", json={"username": "zeta.person"})
    assert duplicate.status_code == 409

    updated = await admin_client.put(
        f"/api/identities/{identity_id}", json={"department": "Platform"}
    )
    assert updated.status_code == 200
    assert updated.json()["department"] == "Platform"

    deleted = await admin_client.delete(f"/api/identities/{identity_id}")
    assert deleted.status_code == 204
    assert (await admin_client.get(f"/api/identities/{identity_id}")).status_code == 404


async def test_entitlement_list_privilege_toggle_and_holders(admin_client: AsyncClient):
    await seed_source_with_data(admin_client)
    response = await admin_client.get("/api/entitlements")
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 2
    devs = next(item for item in body["items"] if item["name"] == "devs")
    assert devs["holder_count"] == 2
    assert devs["is_privileged"] is False

    toggled = await admin_client.put(
        f"/api/entitlements/{devs['id']}", json={"is_privileged": True}
    )
    assert toggled.status_code == 200
    assert toggled.json()["is_privileged"] is True

    holders = await admin_client.get(f"/api/entitlements/{devs['id']}/holders")
    assert holders.status_code == 200
    assert len(holders.json()) == 2

    privileged_only = await admin_client.get("/api/entitlements", params={"privileged": True})
    assert privileged_only.json()["total"] == 1

    stats = await admin_client.get("/api/entitlements/stats")
    assert stats.status_code == 200
    assert stats.json()["total"] == 2
    assert stats.json()["privileged"] == 1


async def test_access_profile_crud_and_assignment(admin_client: AsyncClient):
    await seed_source_with_data(admin_client)
    entitlements = (await admin_client.get("/api/entitlements")).json()["items"]
    source_id = entitlements[0]["source_id"]
    ids = [item["id"] for item in entitlements]
    identities = (await admin_client.get("/api/identities")).json()["items"]

    created = await admin_client.post(
        "/api/access-profiles",
        json={
            "name": "Engineering baseline",
            "description": "Standard engineering access",
            "source_id": source_id,
            "entitlement_ids": ids,
            "identity_ids": [identities[0]["id"]],
        },
    )
    assert created.status_code == 201, created.text
    profile = created.json()
    assert len(profile["entitlements"]) == 2
    assert profile["holder_count"] == 1

    listed = await admin_client.get("/api/access-profiles")
    assert listed.status_code == 200
    assert listed.json()[0]["name"] == "Engineering baseline"

    assigned = await admin_client.post(
        f"/api/access-profiles/{profile['id']}/assign", json={"identity_id": identities[1]["id"]}
    )
    assert assigned.status_code == 200, assigned.text
    assert assigned.json()["holder_count"] == 2

    holders = await admin_client.get(f"/api/access-profiles/{profile['id']}/holders")
    assert holders.status_code == 200
    assert {row["id"] for row in holders.json()} == {
        identities[0]["id"],
        identities[1]["id"],
    }

    unassigned = await admin_client.post(
        f"/api/access-profiles/{profile['id']}/unassign",
        json={"identity_id": identities[1]["id"]},
    )
    assert unassigned.status_code == 200
    assert unassigned.json()["holder_count"] == 1

    deleted = await admin_client.delete(f"/api/access-profiles/{profile['id']}")
    assert deleted.status_code == 204


async def test_access_profile_requires_single_source(admin_client: AsyncClient):
    await seed_source_with_data(admin_client)
    other = (
        await admin_client.post(
            "/api/sources",
            json={
                "name": "Other",
                "source_type": "delimited_file",
                "connector_config": {
                    "has_header": True,
                    "mapping": {
                        "native_id": "id",
                        "account_name": "name",
                        "entitlements": ["groups"],
                    },
                },
            },
        )
    ).json()
    content = "id,name,groups\n1,Someone,ops\n"
    await admin_client.post(
        f"/api/sources/{other['id']}/upload",
        files={"file": ("other.csv", content.encode(), "text/csv")},
    )
    entitlements = (await admin_client.get("/api/entitlements")).json()["items"]
    first = next(item for item in entitlements if item["source_id"] == other["id"])
    second = next(item for item in entitlements if item["source_id"] != other["id"])
    response = await admin_client.post(
        "/api/access-profiles",
        json={
            "name": "Mixed",
            "source_id": other["id"],
            "entitlement_ids": [first["id"], second["id"]],
        },
    )
    assert response.status_code == 422


async def test_identity_profile_crud(admin_client: AsyncClient):
    source = (
        await admin_client.post(
            "/api/sources",
            json={
                "name": "HR Feed",
                "source_type": "delimited_file",
                "is_authoritative": True,
                "connector_config": {
                    "has_header": True,
                    "mapping": {"native_id": "id", "account_name": "name"},
                },
            },
        )
    ).json()
    profiles = (await admin_client.get("/api/identity-profiles")).json()
    assert len(profiles) == 1
    profile = profiles[0]
    assert profile["source_id"] == source["id"]

    updated = await admin_client.put(
        f"/api/identity-profiles/{profile['id']}",
        json={
            "attribute_mappings": [
                {"identity_attr": "username", "source_attr": "email", "transform": "lower"}
            ]
        },
    )
    assert updated.status_code == 200
    assert updated.json()["attribute_mappings"][0]["source_attr"] == "email"

    duplicate = await admin_client.post(
        "/api/identity-profiles",
        json={"name": "Another", "source_id": source["id"]},
    )
    assert duplicate.status_code == 409


async def test_dashboard_shape(admin_client: AsyncClient):
    await seed_source_with_data(admin_client)
    response = await admin_client.get("/api/dashboard")
    assert response.status_code == 200
    body = response.json()
    assert body["kpis"]["identities"]["value"] == 2
    assert body["kpis"]["sources"]["value"] == 1
    assert body["kpis"]["accounts"]["value"] == 2
    accounts = (await admin_client.get("/api/accounts")).json()
    ids = (await admin_client.get("/api/identities")).json()
    assert all(a["identity_id"] is not None for a in accounts), {
        "accounts": accounts,
        "identities": ids,
    }
    assert body["kpis"]["uncorrelated"]["value"] == 0
    assert body["kpis"]["entitlements"]["value"] == 2
    assert len(body["sync_activity"]) == 30
    assert len(body["latest_runs"]) >= 1
    assert len(body["top_entitlements"]) == 2
    assert body["sources_by_type"] == {"delimited_file": 1}


async def test_audit_endpoints(admin_client: AsyncClient):
    await seed_source_with_data(admin_client)
    verify = await admin_client.get("/api/audit/verify")
    assert verify.status_code == 200
    assert verify.json()["ok"] is True
    assert verify.json()["checked"] > 0

    listed = await admin_client.get("/api/audit", params={"action": "sync.run"})
    assert listed.status_code == 200
    assert listed.json()["total"] >= 1

    exported = await admin_client.get("/api/audit/export")
    assert exported.status_code == 200
    assert exported.headers["content-type"].startswith("text/csv")
    assert "sync.run" in exported.text


async def test_users_admin_endpoints(admin_client: AsyncClient):
    created = await admin_client.post(
        "/api/users",
        json={
            "username": "new.auditor",
            "email": "new.auditor@example.com",
            "password": "a-strong-password",
            "role": "auditor",
        },
    )
    assert created.status_code == 201, created.text
    user_id = created.json()["id"]

    listed = await admin_client.get("/api/users")
    assert listed.status_code == 200
    assert any(user["id"] == user_id for user in listed.json())

    updated = await admin_client.put(
        f"/api/users/{user_id}", json={"role": "reviewer", "must_change_password": False}
    )
    assert updated.status_code == 200
    assert updated.json()["role"] == "reviewer"

    deleted = await admin_client.delete(f"/api/users/{user_id}")
    assert deleted.status_code == 204


async def test_users_validation(admin_client: AsyncClient):
    bad_role = await admin_client.post(
        "/api/users",
        json={
            "username": "bad.role",
            "password": "a-strong-password",
            "role": "superadmin",
        },
    )
    assert bad_role.status_code == 422
    duplicate = await admin_client.post(
        "/api/users",
        json={"username": "admin", "password": "a-strong-password", "role": "auditor"},
    )
    assert duplicate.status_code == 409


async def test_last_admin_cannot_be_deleted(admin_client: AsyncClient):
    admin_id = (await admin_client.get("/api/auth/me")).json()["id"]
    response = await admin_client.delete(f"/api/users/{admin_id}")
    assert response.status_code == 409


async def test_settings_endpoints(admin_client: AsyncClient):
    current = await admin_client.get("/api/settings")
    assert current.status_code == 200
    assert current.json()["app_name"]

    updated = await admin_client.put(
        "/api/settings",
        json={
            "app_name": "Acme IAM",
            "session_lifetime_minutes": 120,
            "scheduler_enabled": True,
            "delete_guard_percent": 15,
            "max_login_attempts": 6,
            "lockout_duration_minutes": 20,
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["app_name"] == "Acme IAM"
    assert updated.json()["delete_guard_percent"] == 15

    audit = await admin_client.get("/api/audit", params={"action": "settings.update"})
    assert audit.json()["total"] == 1
