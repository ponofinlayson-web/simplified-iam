"""Phase M: business roles, birthright, role certification, co-occurrence suggestions."""

from __future__ import annotations

from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.services.business_roles import matches_rule

EMPLOYEES = (
    "id,name,email,manager,department,groups\n"
    "1,Alice,alice@example.com,,Engineering,admins\n"
    "2,Bob,bob@example.com,Alice,Engineering,devs\n"
    "3,Cara,cara@example.com,Alice,Sales,sales\n"
)


def _identity(**overrides: Any) -> Identity:
    defaults = {
        "username": "alice@example.com",
        "email": "alice@example.com",
        "display_name": "Alice",
        "department": "Engineering",
        "attributes": {},
    }
    defaults.update(overrides)
    return Identity(**defaults)


async def _seed(client: AsyncClient) -> dict[str, Any]:
    """Authoritative feed (Alice/Bob/Cara) + entitlements, as identities and id maps."""
    login = await client.post(
        "/api/auth/login", json={"username": "admin", "password": "admin-password"}
    )
    assert login.status_code == 200, login.text
    created = await client.post(
        "/api/sources",
        json={
            "name": "Employees",
            "source_type": "delimited_file",
            "is_authoritative": True,
            "connector_config": {
                "delimiter": ",",
                "has_header": True,
                "multi_value_sep": ";",
                "columns": ["id", "name", "email", "manager", "department", "groups"],
                "mapping": {
                    "native_id": "id",
                    "account_name": "name",
                    "display_name": "name",
                    "email": "email",
                    "manager": "manager",
                    "department": "department",
                    "entitlements": ["groups"],
                },
            },
            "correlation_config": [{"account_attr": "email", "identity_attr": "email"}],
        },
    )
    assert created.status_code == 201, created.text
    source = created.json()
    uploaded = await client.post(
        f"/api/sources/{source['id']}/upload",
        files={"file": ("employees.csv", EMPLOYEES.encode(), "text/csv")},
    )
    assert uploaded.status_code == 202, uploaded.text
    identities = {
        row["display_name"]: row
        for row in (await client.get("/api/identities?limit=200")).json()["items"]
    }
    raw = (await client.get(f"/api/entitlements?source_id={source['id']}&limit=200")).json()
    entitlements = raw["items"] if isinstance(raw, dict) else raw
    return {
        "source": source,
        "identities": identities,
        "entitlements": {row["name"]: row["id"] for row in entitlements},
    }


async def _profile(client: AsyncClient, source_id: int, name: str, ent_ids: list[int]) -> int:
    created = await client.post(
        "/api/access-profiles",
        json={"name": name, "source_id": source_id, "entitlement_ids": ent_ids},
    )
    assert created.status_code == 201, created.text
    return created.json()["id"]


# ------------------------------------------------------------------------------------------
# Rule evaluation (unit)
# ------------------------------------------------------------------------------------------


def test_rule_evaluation_operators() -> None:
    identity = _identity(
        username="alice@example.com",
        department="Engineering",
        title="Staff Engineer",
        attributes={"cost_center": "CC-100"},
    )

    def cond(attribute: str, op: str = "eq", **kwargs: Any) -> dict[str, Any]:
        return {"attribute": attribute, "op": op, **kwargs}

    assert matches_rule(identity, {"all": [cond("department", value="Engineering")]})
    assert matches_rule(identity, {"all": [cond("department", "ne", value="Sales")]})
    assert matches_rule(identity, {"all": [cond("title", "contains", value="Engineer")]})
    assert matches_rule(identity, {"all": [cond("username", "starts_with", value="alice")]})
    assert matches_rule(identity, {"all": [cond("username", "ends_with", value="example.com")]})
    assert matches_rule(identity, {"all": [cond("department", "in", value=["Engineering", "Ops"])]})
    assert matches_rule(identity, {"all": [cond("cost_center", "exists")]})
    assert not matches_rule(identity, {"all": [cond("location", "exists")]})
    # any + all compose
    rule = {
        "all": [cond("department", value="Engineering")],
        "any": [cond("title", value="Staff Engineer"), cond("title", value="Manager")],
    }
    assert matches_rule(identity, rule)
    assert not matches_rule(identity, {"all": [], "any": []})
    assert not matches_rule(identity, None)


# ------------------------------------------------------------------------------------------
# Business role CRUD + membership (API)
# ------------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_business_role_crud_and_membership(
    admin_client: AsyncClient, seeded_db: AsyncSession
) -> None:
    seeded = await _seed(admin_client)
    alice = seeded["identities"]["Alice"]
    bob = seeded["identities"]["Bob"]
    # give Alice an attribute the rule can match, and a distinct department for Bob
    alice_identity = await seeded_db.get(Identity, alice["id"])
    alice_identity.attributes = {"team": "platform"}
    await seeded_db.commit()

    created = await admin_client.post(
        "/api/business-roles",
        json={
            "name": "Platform Engineers",
            "description": "Engineering platform",
            "owner_identity_id": alice["id"],
            "membership_rule": {
                "all": [{"attribute": "department", "op": "eq", "value": "Engineering"}]
            },
            "access_profile_ids": [],
        },
    )
    assert created.status_code == 201, created.text
    role = created.json()
    assert role["member_count"] == 2  # Alice + Bob (both Engineering)
    assert {m["username"] for m in role["members"]} == {alice["username"], bob["username"]}
    assert all(m["source"] == "rule" for m in role["members"])

    # manual member (Cara, Sales) adds a third member
    cara = seeded["identities"]["Cara"]
    added = await admin_client.post(
        f"/api/business-roles/{role['id']}/members", json={"identity_id": cara["id"]}
    )
    assert added.status_code == 200, added.text
    members = added.json()["members"]
    by_username = {m["username"]: m for m in members}
    assert by_username[cara["username"]]["source"] == "manual"
    assert len(members) == 3

    # listing + detail
    listing = (await admin_client.get("/api/business-roles")).json()
    assert any(item["id"] == role["id"] for item in listing)
    detail = (await admin_client.get(f"/api/business-roles/{role['id']}")).json()
    assert detail["name"] == "Platform Engineers"

    # RBAC: auditor can read, reviewer cannot create
    await admin_client.post(
        "/api/users",
        json={
            "username": "reviewer",
            "email": "reviewer@example.com",
            "password": "pw-for-tests",
            "role": "reviewer",
        },
    )
    await admin_client.post("/api/auth/logout")
    await admin_client.post(
        "/api/auth/login", json={"username": "reviewer", "password": "pw-for-tests"}
    )
    forbidden = await admin_client.post(
        "/api/business-roles",
        json={"name": "Nope", "access_profile_ids": []},
    )
    assert forbidden.status_code == 403


# ------------------------------------------------------------------------------------------
# Birthright (API)
# ------------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_birthright_auto_approves_non_privileged_and_routes_privileged(
    admin_client: AsyncClient, seeded_db: AsyncSession
) -> None:
    seeded = await _seed(admin_client)
    source_id = seeded["source"]["id"]
    bob = seeded["identities"]["Bob"]
    sales = seeded["entitlements"]["sales"]
    admins = seeded["entitlements"]["admins"]

    # make the admins entitlement privileged (delimited-file entitlements are not by default)
    admin_ent = await seeded_db.get(Entitlement, admins)
    admin_ent.is_privileged = True
    await seeded_db.commit()

    # Bob already holds "devs" through his account; "sales" is the non-privileged profile.
    sales_profile = await _profile(admin_client, source_id, "Sales Access", [sales])
    admin_profile = await _profile(admin_client, source_id, "Platform Admin", [admins])

    created = await admin_client.post(
        "/api/business-roles",
        json={
            "name": "Engineering Bundle",
            "birthright_enabled": True,
            "access_profile_ids": [sales_profile, admin_profile],
        },
    )
    assert created.status_code == 201, created.text
    role_id = created.json()["id"]

    sweep = await admin_client.post(
        f"/api/business-roles/{role_id}/birthright/generate",
        json=[bob["id"]],
    )
    assert sweep.status_code == 200, sweep.text
    result = sweep.json()
    assert result["auto_approved"] == 1
    assert result["routed"] == 1

    requests = (await admin_client.get(f"/api/requests?identity_id={bob['id']}&limit=200")).json()
    items = requests["items"] if isinstance(requests, dict) else requests
    by_profile = {item["access_profile_id"]: item for item in items}
    assert by_profile[sales_profile]["status"] == "approved"
    assert by_profile[admin_profile]["status"] in ("pending", "pending_override")


# ------------------------------------------------------------------------------------------
# Role certification (API)
# ------------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_role_certification_lifecycle(
    admin_client: AsyncClient, seeded_db: AsyncSession
) -> None:
    seeded = await _seed(admin_client)
    alice = seeded["identities"]["Alice"]
    cara = seeded["identities"]["Cara"]

    role = (
        await admin_client.post(
            "/api/business-roles",
            json={"name": "Cert Target", "access_profile_ids": []},
        )
    ).json()
    # two manual members so the snapshot is deterministic
    for identity_id in (alice["id"], cara["id"]):
        await admin_client.post(
            f"/api/business-roles/{role['id']}/members", json={"identity_id": identity_id}
        )

    certification = (
        await admin_client.post(
            "/api/role-certifications",
            json={
                "business_role_id": role["id"],
                "name": "Q4 certification",
                "reviewer_identity_id": alice["id"],
            },
        )
    ).json()
    assert certification["total"] == 2
    assert certification["pending"] == 2

    started = await admin_client.post(f"/api/role-certifications/{certification['id']}/start")
    assert started.status_code == 200, started.text

    # remove requires a comment
    first = certification["items"][0]
    no_comment = await admin_client.post(
        f"/api/role-certifications/{certification['id']}/items/{first['id']}/decide",
        json={"decision": "remove"},
    )
    assert no_comment.status_code == 400

    # decide keep for one, remove for the other
    for item in certification["items"]:
        decision = "keep" if item["identity_id"] == alice["id"] else "remove"
        decided = await admin_client.post(
            f"/api/role-certifications/{certification['id']}/items/{item['id']}/decide",
            json={"decision": decision, "comment": "reviewed"},
        )
        assert decided.status_code == 200, decided.text

    completed = await admin_client.post(f"/api/role-certifications/{certification['id']}/complete")
    assert completed.status_code == 200, completed.text
    body = completed.json()
    assert body["status"] == "completed"
    assert body["kept"] == 1
    assert body["removed"] == 1

    # the removed manual member is gone from the role
    detail = (await admin_client.get(f"/api/business-roles/{role['id']}")).json()
    assert {m["id"] for m in detail["members"]} == {alice["id"]}


# ------------------------------------------------------------------------------------------
# Co-occurrence suggestions (API)
# ------------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cooccurrence_suggestions(admin_client: AsyncClient) -> None:
    seeded = await _seed(admin_client)
    source_id = seeded["source"]["id"]
    alice = seeded["identities"]["Alice"]
    bob = seeded["identities"]["Bob"]
    devs = seeded["entitlements"]["devs"]
    admins = seeded["entitlements"]["admins"]

    dev_profile = await _profile(admin_client, source_id, "Developer", [devs])
    admin_profile = await _profile(admin_client, source_id, "Platform Admin", [admins])
    for profile_id in (dev_profile, admin_profile):
        for identity_id in (alice["id"], bob["id"]):
            assigned = await admin_client.post(
                f"/api/access-profiles/{profile_id}/assign",
                json={"identity_id": identity_id},
            )
            assert assigned.status_code == 200, assigned.text

    suggestions = (await admin_client.get("/api/business-roles/suggestions")).json()
    assert any(
        set(item["access_profile_ids"]) == {dev_profile, admin_profile}
        and item["shared_holder_count"] >= 2
        for item in suggestions
    )
