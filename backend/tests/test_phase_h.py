"""Phase H: identity precedence, routing, independence, remediation, notification policies."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from httpx import AsyncClient

pytestmark = pytest.mark.asyncio

EMPLOYEES = (
    "id,name,email,manager,department,groups\n"
    "1,Alice,alice@example.com,,Engineering,admins\n"
    "2,Bob,bob@example.com,Alice,Sales,devs\n"
)
# The HR feed has Bob in a different department with a different manager (Carol).
HR_FEED = (
    "id,name,email,manager,department,groups\n"
    "2,Bob,bob@example.com,Carol,Marketing,devs\n"
    "3,Carol,carol@example.com,,Marketing,admins\n"
)


async def _login(ac: AsyncClient, username: str = "admin", password: str = "admin-password"):
    response = await ac.post(
        "/api/auth/login", json={"username": username, "password": password}
    )
    assert response.status_code == 200, response.text


async def _upload(ac: AsyncClient, name: str, csv: str) -> dict[str, Any]:
    created = await ac.post(
        "/api/sources",
        json={
            "name": name,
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
    uploaded = await ac.post(
        f"/api/sources/{source['id']}/upload",
        files={"file": (f"{name}.csv", csv.encode(), "text/csv")},
    )
    assert uploaded.status_code == 202, uploaded.text
    return source


async def _make_user(
    ac: AsyncClient, username: str, role: str, identity_id: int | None = None
) -> None:
    response = await ac.post(
        "/api/users",
        json={
            "username": username,
            "email": f"{username}@example.com",
            "password": f"{username}-password",
            "role": role,
            "identity_id": identity_id,
        },
    )
    assert response.status_code == 201, response.text


async def _identities(ac: AsyncClient) -> list[dict[str, Any]]:
    return (await ac.get("/api/identities?limit=200")).json()["items"]


async def _identity(ac: AsyncClient, name: str) -> dict[str, Any]:
    """Find an identity by display name (usernames are emails from the correlation rule)."""
    for row in await _identities(ac):
        if row["display_name"] == name or row["username"] == name:
            return row
    raise AssertionError(f"{name} not found")


def _set_flag(source: dict[str, Any], flag: bool) -> dict[str, Any]:
    return {"is_authoritative": flag}


async def _authoritative(ac: AsyncClient, source: dict[str, Any]) -> None:
    response = await ac.put(
        f"/api/sources/{source['id']}", json={"is_authoritative": True}
    )
    assert response.status_code == 200, response.text


async def _two_sources(client: AsyncClient) -> tuple[dict, dict]:
    employees = await _upload(client, "Employees", EMPLOYEES)
    hr = await _upload(client, "HR feed", HR_FEED)
    return employees, hr


# --------------------------------------------------------------------------------------------
# 1. Authoritative precedence
# -------------------------------------------------------------------------------------------


async def test_precedence_top_source_supplies_all_attributes(client: AsyncClient):
    await _login(client)
    employees, hr = await _two_sources(client)

    # Default order = creation order (Employees first): Bob keeps the Employees attributes.
    precedence = (await client.get("/api/identities/precedence")).json()
    assert [row["id"] for row in precedence["order"]] == [employees["id"], hr["id"]]
    bob = await _identity(client, "Bob")
    assert bob["department"] == "Sales"
    assert bob["manager_identity_id"] == (await _identity(client, "Alice"))["id"]
    assert bob["attribute_source_id"] == employees["id"]
    assert bob["attribute_source_name"] == "Employees"

    # Preview the flip: Employees → HR feed on top.
    preview = await client.post(
        "/api/identities/precedence/preview",
        json={"source_ids": [hr["id"], employees["id"]]},
    )
    assert preview.status_code == 200, preview.text
    impact = preview.json()
    assert impact["attribute_source_changed"] == 1, impact
    assert impact["identities_affected"] >= 1
    assert impact["sample"], impact
    assert impact["sample"][0]["username"] == "bob@example.com"

    # Apply: the recompute runs in the same request.
    applied = await client.put(
        "/api/identities/precedence",
        json={"source_ids": [hr["id"], employees["id"]], "confirm": True},
    )
    assert applied.status_code == 200, applied.text
    body = applied.json()
    assert body["source_ids"] == [hr["id"], employees["id"]]
    assert body["recompute"]["attribute_source_changed"] >= 1, body
    assert body["recompute"]["manager_changed"] >= 1, body

    bob = await _identity(client, "Bob")
    assert bob["department"] == "Marketing"
    assert bob["attribute_source_id"] == hr["id"]
    carol = await _identity(client, "Carol")
    assert carol["attribute_source_id"] == hr["id"]


async def test_precedence_low_source_sync_never_writes_attributes(client: AsyncClient):
    await _login(client)
    employees, hr = await _two_sources(client)
    # Put HR feed on top first.
    await client.put(
        "/api/identities/precedence",
        json={"source_ids": [hr["id"], employees["id"]], "confirm": True},
    )
    # Re-sync the *lower* source: Bob must keep HR feed's attributes.
    synced = await client.post(f"/api/sources/{employees['id']}/sync")
    assert synced.status_code in (200, 201, 202), synced.text
    bob = await _identity(client, "Bob")
    assert bob["department"] == "Marketing"
    assert bob["attribute_source_id"] == hr["id"]


async def test_precedence_requires_confirm_and_validates(client: AsyncClient):
    await _login(client)
    employees, hr = await _two_sources(client)
    unconfirmed = await client.put(
        "/api/identities/precedence", json={"source_ids": [hr["id"], employees["id"]]}
    )
    assert unconfirmed.status_code == 428, unconfirmed.text
    # A retired/unknown id is dropped, a missing authoritative source is appended.
    saved = await client.put(
        "/api/identities/precedence",
        json={"source_ids": [hr["id"], 999999], "confirm": True},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["source_ids"] == [hr["id"], employees["id"]]


async def test_precedence_missing_value_is_not_backfilled(client: AsyncClient):
    """HR feed's Carol row has no manager: the empty value stays empty, not filled from below."""
    await _login(client)
    employees, hr = await _two_sources(client)
    await client.put(
        "/api/identities/precedence",
        json={"source_ids": [hr["id"], employees["id"]], "confirm": True},
    )
    bob = await _identity(client, "Bob")
    assert bob["manager_identity_id"] == (await _identity(client, "Carol"))["id"]
    # Recompute is idempotent: nothing changes on the second run.
    again = await client.post("/api/identities/recompute")
    assert again.status_code == 200, again.text
    assert again.json()["attribute_source_changed"] == 0
    assert again.json()["manager_changed"] == 0


async def test_precedence_manager_lock_honoured(client: AsyncClient):
    await _login(client)
    employees, hr = await _two_sources(client)
    bob = await _identity(client, "Bob")
    carol = await _identity(client, "Carol")
    # An admin sets the manager by hand → locked.
    updated = await client.put(
        f"/api/identities/{bob['id']}", json={"manager_identity_id": carol["id"]}
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["manager_locked"] is True
    # Flip precedence: a locked manager survives the recompute.
    await client.put(
        "/api/identities/precedence",
        json={"source_ids": [hr["id"], employees["id"]], "confirm": True},
    )
    bob = await _identity(client, "Bob")
    assert bob["manager_identity_id"] == carol["id"]
    assert bob["manager_locked"] is True
    # Unlock hands the field back to the authoritative source (Carol is also HR feed's manager).
    unlocked = await client.put(
        f"/api/identities/{bob['id']}", json={"manager_locked": False}
    )
    assert unlocked.status_code == 200
    assert unlocked.json()["manager_locked"] is False


async def test_precedence_authoritative_flag_flip_normalises_order(client: AsyncClient):
    await _login(client)
    employees, hr = await _two_sources(client)
    # A third authoritative source joins at the bottom.
    extra = await _upload(client, "Contractors", "id,name,email,groups\n9,Dan,dan@example.com,x\n")
    precedence = (await client.get("/api/identities/precedence")).json()
    assert [row["id"] for row in precedence["order"]] == [
        employees["id"],
        hr["id"],
        extra["id"],
    ]
    # Turning it non-authoritative removes it from the order and drops provenance.
    off = await client.put(f"/api/sources/{extra['id']}", json={"is_authoritative": False})
    assert off.status_code == 200, off.text
    precedence = (await client.get("/api/identities/precedence")).json()
    assert [row["id"] for row in precedence["order"]] == [employees["id"], hr["id"]]
    assert extra["id"] in [row["id"] for row in precedence["non_authoritative"]]
    dan = await _identity(client, "Dan")
    assert dan["attribute_source_id"] is None  # no authoritative account left
    # Turning it back on restores it at the bottom and re-claims Dan.
    on = await client.put(f"/api/sources/{extra['id']}", json={"is_authoritative": True})
    assert on.status_code == 200
    dan = await _identity(client, "Dan")
    assert dan["attribute_source_id"] == extra["id"]
