"""Phase H: identity precedence, routing, independence, remediation, notification policies."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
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
    response = await ac.post("/api/auth/login", json={"username": username, "password": password})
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
    response = await ac.put(f"/api/sources/{source['id']}", json={"is_authoritative": True})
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
    # The sample names the managers behind the ids: the modal prints "manager → Carol".
    assert impact["sample"][0]["manager"] == {
        "before": (await _identity(client, "Alice"))["id"],
        "after": (await _identity(client, "Carol"))["id"],
        "before_name": "Alice",
        "after_name": "Carol",
    }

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

    # The identity detail provenance card: winning source, rank, fields, manual fields.
    provenance = (await client.get(f"/api/identities/precedence/source/{bob['id']}")).json()
    assert provenance["source_id"] == hr["id"]
    assert provenance["source_name"] == "HR feed"
    assert provenance["rank"] == 1
    assert provenance["authoritative"] is True
    assert "department" in provenance["fields"]
    assert provenance["manual_fields"] == []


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


async def test_precedence_preview_says_when_the_manager_is_cleared(client: AsyncClient):
    """A winner without a manager for the identity clears it: the preview says so, not a bare id."""
    await _login(client)
    employees, hr = await _two_sources(client)
    bare = await _upload(
        client,
        "Bare roster",
        "id,name,email,manager,department,groups\n2,Bob,bob@example.com,,Ops,\n",
    )

    preview = await client.post(
        "/api/identities/precedence/preview",
        json={"source_ids": [bare["id"], hr["id"], employees["id"]]},
    )
    assert preview.status_code == 200, preview.text
    rows = [row for row in preview.json()["sample"] if row["username"] == "bob@example.com"]
    assert len(rows) == 1, preview.json()
    assert rows[0]["manager"] == {
        "before": (await _identity(client, "Alice"))["id"],
        "after": None,
        "before_name": "Alice",
        "after_name": None,
    }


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
    unlocked = await client.put(f"/api/identities/{bob['id']}", json={"manager_locked": False})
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


# -------------------------------------------------------------------------------------------
# §2 Routing / mappings
# ------------------------------------------------------------------------------------------


async def _set_owner_technician(
    ac: AsyncClient, source: dict[str, Any], owner: int | None, technician: int | None
) -> None:
    response = await ac.put(
        f"/api/sources/{source['id']}",
        json={"owner_identity_id": owner, "technician_identity_id": technician},
    )
    assert response.status_code == 200, response.text


async def test_routing_settings_defaults_and_roundtrip(client: AsyncClient):
    await _login(client)
    await _two_sources(client)
    settings = (await client.get("/api/settings/routing")).json()
    assert settings["default_revoke_route"] == ["technician", "source_owner", "administrator"]
    assert settings["default_approval_route"] == ["manager", "source_owner"]
    assert settings["default_fulfilment_route"] == ["technician", "administrator"]
    assert settings["default_technician_identity_id"] is None
    assert settings["fallback_to_admins"] is True
    assert settings["allow_self_review"] is False
    assert settings["allow_on_behalf"] is True
    assert settings["require_justification"] is False
    assert settings["max_open_per_identity"] == 5
    alice = await _identity(client, "Alice")
    saved = await client.put(
        "/api/settings/routing",
        json={
            "default_revoke_route": ["technician", "administrator"],
            "default_approval_route": ["manager"],
            "default_fulfilment_route": ["technician"],
            "default_technician_identity_id": alice["id"],
            "fallback_to_admins": False,
            "allow_self_review": True,
            "allow_on_behalf": False,
            "require_justification": True,
            "max_open_per_identity": 3,
        },
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["default_revoke_route"] == ["technician", "administrator"]
    assert body["default_technician_identity_id"] == alice["id"]
    assert body["default_technician_name"] == "Alice"
    assert body["fallback_to_admins"] is False
    assert body["max_open_per_identity"] == 3
    # Unknown roles are rejected; an empty route falls back to the seeded default.
    rejected = await client.put(
        "/api/settings/routing",
        json={"default_revoke_route": ["manager", "nonsense"], "default_approval_route": []},
    )
    assert rejected.status_code == 422, rejected.text
    cleaned = await client.put(
        "/api/settings/routing",
        json={"default_revoke_route": ["manager", "manager"], "default_approval_route": []},
    )
    assert cleaned.status_code == 200, cleaned.text
    assert cleaned.json()["default_revoke_route"] == ["manager"]
    assert cleaned.json()["default_approval_route"] == ["manager", "source_owner"]
    audit = (await client.get("/api/audit?limit=50")).json()
    assert any(row["action"] == "settings.routing.update" for row in audit["items"])


async def test_source_owner_and_technician_mappings(client: AsyncClient):
    await _login(client)
    employees, _hr = await _two_sources(client)
    alice, bob, carol = (
        await _identity(client, "Alice"),
        await _identity(client, "Bob"),
        await _identity(client, "Carol"),
    )
    await _set_owner_technician(client, employees, owner=alice["id"], technician=carol["id"])
    listed = (await client.get(f"/api/sources/{employees['id']}")).json()
    assert listed["owner_identity_id"] == alice["id"]
    assert listed["technician_identity_id"] == carol["id"]
    assert listed["technician_name"] == "Carol"
    assert listed["owner_name"] == "Alice"
    # The route preview resolves technician → Carol (source) and source_owner → Alice.
    preview = await client.post(
        "/api/settings/routing/preview",
        json={
            "route": ["technician"],
            "identity_id": bob["id"],
            "source_id": employees["id"],
        },
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["identity_id"] == carol["id"]
    preview = await client.post(
        "/api/settings/routing/preview",
        json={"route": ["source_owner"], "identity_id": bob["id"], "source_id": employees["id"]},
    )
    assert preview.json()["identity_id"] == alice["id"]
    # Bob's manager set by hand → locked; unlock → authoritative again.
    updated = await client.put(
        f"/api/identities/{bob['id']}", json={"manager_identity_id": carol["id"]}
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["manager_locked"] is True
    assert updated.json()["manager_identity_id"] == carol["id"]
    unlocked = await client.put(f"/api/identities/{bob['id']}", json={"manager_locked": False})
    assert unlocked.status_code == 200
    assert unlocked.json()["manager_locked"] is False


@pytest.mark.parametrize(
    ("route", "expected_role", "expected_id_key"),
    [
        (["manager"], "manager", "manager"),
        (["source_owner"], "source_owner", "owner"),
        (["technician"], "technician", "technician"),
        (["technician", "source_owner", "administrator"], "technician", "technician"),
        (["source_owner", "technician"], "source_owner", "owner"),
        (["administrator", "manager"], "administrator", None),
        (["other"], "other", "other"),
    ],
)
async def test_resolve_route_roles_table_driven(
    client: AsyncClient, route, expected_role, expected_id_key
):
    """Every role resolves to the right person; the first resolvable role wins."""
    await _login(client)
    employees, _hr = await _two_sources(client)
    alice, bob, carol = (
        await _identity(client, "Alice"),
        await _identity(client, "Bob"),
        await _identity(client, "Carol"),
    )
    await _set_owner_technician(client, employees, owner=alice["id"], technician=carol["id"])
    if expected_id_key is None:
        expected_id = None
    else:
        expected_id = {
            "manager": alice["id"],
            "owner": alice["id"],
            "technician": carol["id"],
            "other": carol["id"],
        }[expected_id_key]
    response = await client.post(
        "/api/settings/routing/preview",
        json={
            "route": route,
            "identity_id": bob["id"],
            "source_id": employees["id"],
            "other_identity_id": carol["id"],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["role"] == expected_role, body
    assert body["identity_id"] == expected_id, body
    assert body["is_admin_fallback"] is (
        expected_role == "administrator" and route[0] != "administrator"
    )


async def test_resolve_route_exclusion_and_fallback(client: AsyncClient):
    await _login(client)
    employees, _hr = await _two_sources(client)
    bob, _alice, _carol = (
        await _identity(client, "Bob"),
        await _identity(client, "Alice"),
        await _identity(client, "Carol"),
    )
    await _set_owner_technician(client, employees, owner=bob["id"], technician=bob["id"])
    # The source owner and technician are both the person under review → both skipped.
    response = await client.post(
        "/api/settings/routing/preview",
        json={
            "route": ["source_owner", "technician"],
            "identity_id": bob["id"],
            "source_id": employees["id"],
            "exclude_identity_id": bob["id"],
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["role"] == "administrator"
    assert body["is_admin_fallback"] is True
    assert {row["role"] for row in body["skipped"]} == {"source_owner", "technician"}
    assert all(row["reason"] == "is the person under review" for row in body["skipped"])
    # Without the admin fallback nobody is left.
    response = await client.post(
        "/api/settings/routing/preview",
        json={
            "route": ["source_owner", "technician"],
            "identity_id": bob["id"],
            "source_id": employees["id"],
            "exclude_identity_id": bob["id"],
            "fallback_to_admins": False,
        },
    )
    body = response.json()
    assert body["role"] is None
    assert body["identity_id"] is None
    assert body["is_admin_fallback"] is False


async def test_resolve_route_default_technician_used_when_source_has_none(client: AsyncClient):
    await _login(client)
    employees, _hr = await _two_sources(client)
    alice, bob, carol = (
        await _identity(client, "Alice"),
        await _identity(client, "Bob"),
        await _identity(client, "Carol"),
    )
    await client.put(
        "/api/settings/routing",
        json={
            "default_technician_identity_id": carol["id"],
            "default_revoke_route": ["technician"],
            "default_approval_route": ["manager"],
            "default_fulfilment_route": ["technician"],
        },
    )
    # No per-source technician: the default one is used.
    response = await client.post(
        "/api/settings/routing/preview",
        json={"route": ["technician"], "identity_id": bob["id"], "source_id": employees["id"]},
    )
    assert response.json()["identity_id"] == carol["id"]
    # A per-source technician wins over the default.
    await _set_owner_technician(client, employees, owner=alice["id"], technician=alice["id"])
    response = await client.post(
        "/api/settings/routing/preview",
        json={"route": ["technician"], "identity_id": bob["id"], "source_id": employees["id"]},
    )
    assert response.json()["identity_id"] == alice["id"]


# -------------------------------------------------------------------------------------------
# §3 Certification independence
# ------------------------------------------------------------------------------------------


async def _create_user(
    ac: AsyncClient, username: str, role: str, identity_id: int | None, password: str
) -> None:
    response = await ac.post(
        "/api/users",
        json={
            "username": username,
            "email": f"{username}@example.com",
            "password": password,
            "role": role,
            "identity_id": identity_id,
            "must_change_password": False,
        },
    )
    assert response.status_code == 201, response.text


async def _login_as(ac: AsyncClient, username: str, password: str) -> None:
    response = await ac.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text


async def _logout(ac: AsyncClient) -> None:
    await ac.post("/api/auth/logout")


async def _campaign(ac: AsyncClient, reviewer_id: int, **overrides) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": "Q1 access review",
        "reviewer_identity_id": reviewer_id,
    }
    payload.update(overrides)
    response = await ac.post("/api/campaigns", json=payload)
    assert response.status_code == 201, response.text
    campaign = response.json()
    estimate = await ac.post(f"/api/campaigns/{campaign['id']}/generate")
    assert estimate.status_code == 200, estimate.text
    started = await ac.post(f"/api/campaigns/{campaign['id']}/start")
    assert started.status_code == 200, started.text
    return (await ac.get(f"/api/campaigns/{campaign['id']}")).json()


async def _items(ac: AsyncClient, campaign_id: int) -> list[dict[str, Any]]:
    response = await ac.get(f"/api/campaigns/{campaign_id}/items?limit=500")
    assert response.status_code == 200, response.text
    return response.json()["items"]


async def test_self_review_auto_reassigns_to_manager_at_generation(client: AsyncClient):
    """Bob is the reviewer and his own items are in scope → they go to his manager Alice."""
    await _login(client)
    employees, _hr = await _two_sources(client)
    alice, bob = await _identity(client, "Alice"), await _identity(client, "Bob")
    # Keep the Employees source as Bob's attribute source so his manager is Alice.
    await client.put(
        "/api/identities/precedence",
        json={"source_ids": [employees["id"], _hr["id"]], "confirm": True},
    )
    bob = await _identity(client, "Bob")
    assert bob["manager_identity_id"] == alice["id"], bob
    campaign = await _campaign(client, reviewer_id=bob["id"])
    items = await _items(client, campaign["id"])
    mine = [row for row in items if row["identity_id"] == bob["id"]]
    assert mine, items
    for row in mine:
        assert row["assignee_identity_id"] == alice["id"], row
        assert row["self_review_locked"] is False
        assert row["reassigned_from_identity_id"] == bob["id"]
        assert row["reassignment_reason"] == "self-review: assigned to the manager"
    # The reviewer queue reflects the effective assignee (Alice, not Bob).
    await _create_user(client, "alice-login", "reviewer", alice["id"], "alice-pass-1")
    await _create_user(client, "bob-login", "reviewer", bob["id"], "bob-pass-1")
    await _logout(client)
    await _login_as(client, "alice-login", "alice-pass-1")
    queue = await client.get("/api/reviews/queue")
    assert queue.status_code == 200, queue.text
    queued_ids = {row["item"]["id"] for row in queue.json()["items"]}
    assert {row["id"] for row in mine} <= queued_ids, queue.json()
    # Bob, the campaign reviewer, does not see his own items (they moved to Alice).
    await _logout(client)
    await _login_as(client, "bob-login", "bob-pass-1")
    bob_queue = await client.get("/api/reviews/queue")
    bob_ids = {row["item"]["id"] for row in bob_queue.json()["items"]}
    assert not ({row["id"] for row in mine} & bob_ids)


async def test_self_review_locked_without_manager(client: AsyncClient):
    """Alice has no manager → her own items stay locked and she gets a 403 with the code."""
    await _login(client)
    await _two_sources(client)
    alice = await _identity(client, "Alice")
    campaign = await _campaign(client, reviewer_id=alice["id"])
    items = await _items(client, campaign["id"])
    mine = [row for row in items if row["identity_id"] == alice["id"]]
    assert mine, items
    for row in mine:
        assert row["self_review_locked"] is True, row
        assert row["assignee_identity_id"] == alice["id"]
    # Alice (a reviewer login linked to her identity) cannot decide her own item.
    await _create_user(client, "alice-login", "reviewer", alice["id"], "alice-pass-1")
    await _logout(client)
    await _login_as(client, "alice-login", "alice-pass-1")
    target = mine[0]
    refused = await client.post(
        f"/api/campaigns/{campaign['id']}/items/{target['id']}/decide",
        json={"decision": "approved", "comment": "looks fine"},
    )
    assert refused.status_code == 403, refused.text
    assert "self_review_requires_override" in refused.text, refused.text


async def test_admin_who_is_reviewee_is_also_refused(client: AsyncClient):
    await _login(client)
    await _two_sources(client)
    alice = await _identity(client, "Alice")
    # The bootstrap admin is linked to Alice's identity.
    users = (await client.get("/api/users")).json()
    admin_row = next(row for row in users if row["username"] == "admin")
    linked = await client.put(f"/api/users/{admin_row['id']}", json={"identity_id": alice["id"]})
    assert linked.status_code == 200, linked.text
    campaign = await _campaign(client, reviewer_id=alice["id"])
    items = await _items(client, campaign["id"])
    target = next(row for row in items if row["identity_id"] == alice["id"])
    refused = await client.post(
        f"/api/campaigns/{campaign['id']}/items/{target['id']}/decide",
        json={"decision": "approved", "comment": "admin approving own access"},
    )
    assert refused.status_code == 403, refused.text
    assert "self_review_requires_override" in refused.text
    # An admin who is NOT the reviewee may decide (override not needed).
    target_other = next(row for row in items if row["identity_id"] != alice["id"])
    ok = await client.post(
        f"/api/campaigns/{campaign['id']}/items/{target_other['id']}/decide",
        json={"decision": "approved", "comment": "admin approving someone else"},
    )
    assert ok.status_code == 200, ok.text


async def test_override_flow_unlocks_and_records_override_id(client: AsyncClient):
    await _login(client)
    await _two_sources(client)
    alice = await _identity(client, "Alice")
    campaign = await _campaign(client, reviewer_id=alice["id"])
    items = await _items(client, campaign["id"])
    target = next(row for row in items if row["identity_id"] == alice["id"])
    assert target["self_review_locked"] is True
    # The locked person requests an override with a reason.
    await _create_user(client, "alice-login", "reviewer", alice["id"], "alice-pass-1")
    await _logout(client)
    await _login_as(client, "alice-login", "alice-pass-1")
    requested = await client.post(
        "/api/overrides",
        json={
            "reference_type": "campaign_item",
            "reference_id": target["id"],
            "reason": "I am the only person who knows this system",
        },
    )
    assert requested.status_code == 200, requested.text
    override = requested.json()
    assert override["status"] == "pending"
    # Still locked until an admin approves.
    still = await client.post(
        f"/api/campaigns/{campaign['id']}/items/{target['id']}/decide",
        json={"decision": "approved", "comment": "trying again"},
    )
    assert still.status_code == 403
    # The bootstrap admin approves (they are not Alice).
    await _logout(client)
    await _login(client)
    approved = await client.post(
        f"/api/overrides/{override['id']}/decide", json={"approve": True, "note": "ok for audit"}
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    # Now Alice can decide, and the decision carries the override id.
    await _logout(client)
    await _login_as(client, "alice-login", "alice-pass-1")
    decided = await client.post(
        f"/api/campaigns/{campaign['id']}/items/{target['id']}/decide",
        json={"decision": "approved", "comment": "approved under override"},
    )
    assert decided.status_code == 200, decided.text
    items = await _items(client, campaign["id"])
    done = next(row for row in items if row["id"] == target["id"])
    assert done["decision"] == "approved"
    assert done["override_id"] == override["id"]
    # Audit carries both the request and the decision.
    await _logout(client)
    await _login(client)
    audit = (await client.get("/api/audit?limit=100")).json()
    actions = {row["action"] for row in audit["items"]}
    assert {"override.request", "override.decide"} <= actions, actions


async def test_override_rejected_keeps_item_locked(client: AsyncClient):
    await _login(client)
    await _two_sources(client)
    alice = await _identity(client, "Alice")
    campaign = await _campaign(client, reviewer_id=alice["id"])
    items = await _items(client, campaign["id"])
    target = next(row for row in items if row["identity_id"] == alice["id"])
    await _create_user(client, "alice-login", "reviewer", alice["id"], "alice-pass-1")
    await _logout(client)
    await _login_as(client, "alice-login", "alice-pass-1")
    requested = await client.post(
        "/api/overrides",
        json={
            "reference_type": "campaign_item",
            "reference_id": target["id"],
            "reason": "please",
        },
    )
    override = requested.json()
    await _logout(client)
    await _login(client)
    rejected = await client.post(
        f"/api/overrides/{override['id']}/decide", json={"approve": False, "note": "no"}
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "rejected"
    await _logout(client)
    await _login_as(client, "alice-login", "alice-pass-1")
    still = await client.post(
        f"/api/campaigns/{campaign['id']}/items/{target['id']}/decide",
        json={"decision": "approved", "comment": "still trying"},
    )
    assert still.status_code == 403, still.text


async def test_override_rejected_then_requested_again_replaces_the_row(client: AsyncClient):
    """The ledger keeps one row per reference: a decided request is replaced, never a 500."""
    await _login(client)
    await _two_sources(client)
    alice = await _identity(client, "Alice")
    campaign = await _campaign(client, reviewer_id=alice["id"])
    items = await _items(client, campaign["id"])
    target = next(row for row in items if row["identity_id"] == alice["id"])
    await _create_user(client, "alice-login", "reviewer", alice["id"], "alice-pass-1")
    await _logout(client)
    await _login_as(client, "alice-login", "alice-pass-1")
    first = await client.post(
        "/api/overrides",
        json={"reference_type": "campaign_item", "reference_id": target["id"], "reason": "first"},
    )
    assert first.status_code in (200, 201), first.text
    await _logout(client)
    await _login(client)
    rejected = await client.post(
        f"/api/overrides/{first.json()['id']}/decide", json={"approve": False, "note": "no"}
    )
    assert rejected.status_code == 200, rejected.text
    await _logout(client)
    await _login_as(client, "alice-login", "alice-pass-1")
    second = await client.post(
        "/api/overrides",
        json={"reference_type": "campaign_item", "reference_id": target["id"], "reason": "second"},
    )
    assert second.status_code in (200, 201), second.text
    assert second.json()["status"] == "pending"
    # SQLite reuses the deleted row's id, so the replacement is proven by the ledger, not the id.
    listing = await client.get("/api/overrides?status=pending&limit=500")
    mine = [
        row
        for row in listing.json()["items"]
        if row["reference_type"] == "campaign_item" and row["reference_id"] == target["id"]
    ]
    assert len(mine) == 1 and mine[0]["reason"] == "second", mine


async def test_admin_cannot_approve_own_override(client: AsyncClient):
    await _login(client)
    await _two_sources(client)
    alice = await _identity(client, "Alice")
    # Link the bootstrap admin to Alice so the request is "for themselves".
    users = (await client.get("/api/users")).json()
    admin_row = next(row for row in users if row["username"] == "admin")
    await client.put(f"/api/users/{admin_row['id']}", json={"identity_id": alice["id"]})
    campaign = await _campaign(client, reviewer_id=alice["id"])
    items = await _items(client, campaign["id"])
    target = next(row for row in items if row["identity_id"] == alice["id"])
    # An admin may file the request on the locked person's behalf.
    requested = await client.post(
        "/api/overrides",
        json={
            "reference_type": "campaign_item",
            "reference_id": target["id"],
            "reason": "I am the admin and the reviewee",
        },
    )
    assert requested.status_code == 200, requested.text
    override = requested.json()
    own = await client.post(
        f"/api/overrides/{override['id']}/decide", json={"approve": True, "note": "self"}
    )
    assert own.status_code == 403, own.text
    assert "own access" in own.text, own.text
    # A second admin, linked to another identity, can approve it.
    bob = await _identity(client, "Bob")
    await _create_user(client, "admin-bob", "admin", bob["id"], "bob-pass-1")
    await _logout(client)
    await _login_as(client, "admin-bob", "bob-pass-1")
    approved = await client.post(
        f"/api/overrides/{override['id']}/decide", json={"approve": True, "note": "second admin"}
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    assert approved.json()["decided_by"] == "admin-bob"


async def test_allow_self_review_campaign_permits_decision(client: AsyncClient):
    await _login(client)
    await _two_sources(client)
    alice = await _identity(client, "Alice")
    campaign = await _campaign(client, reviewer_id=alice["id"], allow_self_review=True)
    assert campaign["allow_self_review"] is True
    items = await _items(client, campaign["id"])
    mine = [row for row in items if row["identity_id"] == alice["id"]]
    assert mine
    assert all(row["self_review_locked"] is False for row in mine)
    # Alice is linked to the bootstrap admin in this test: the admin decides her own item
    # because the campaign allows self-review.
    users = (await client.get("/api/users")).json()
    admin_row = next(row for row in users if row["username"] == "admin")
    await client.put(f"/api/users/{admin_row['id']}", json={"identity_id": alice["id"]})
    decided = await client.post(
        f"/api/campaigns/{campaign['id']}/items/{mine[0]['id']}/decide",
        json={"decision": "approved", "comment": "self-review allowed"},
    )
    assert decided.status_code == 200, decided.text
    # An admin other than the reviewee is always allowed (and this is recorded).
    audit = (await client.get("/api/audit?limit=100")).json()
    decision_entries = [row for row in audit["items"] if row["action"] == "campaign_decision"]
    assert decision_entries, audit["items"]
    assert decision_entries[0]["details"]["decision"] == "approved"


# -------------------------------------------------------------------------------------------
# §3 Reassignment
# ------------------------------------------------------------------------------------------


async def test_reassign_to_manager_and_technician_with_reason(client: AsyncClient):
    await _login(client)
    employees, hr = await _two_sources(client)
    alice, bob, carol = (
        await _identity(client, "Alice"),
        await _identity(client, "Bob"),
        await _identity(client, "Carol"),
    )
    await _set_owner_technician(client, employees, owner=alice["id"], technician=carol["id"])
    await _set_owner_technician(client, hr, owner=alice["id"], technician=carol["id"])
    campaign = await _campaign(client, reviewer_id=carol["id"])
    items = await _items(client, campaign["id"])
    bob_items = [row for row in items if row["identity_id"] == bob["id"]]
    assert bob_items
    target_ids = [row["id"] for row in bob_items]
    # Carol gets a login so the reassignment also produces an in-app notification.
    await _create_user(client, "carol-login", "reviewer", carol["id"], "carol-pass-1")
    # Without a reason → 422 (field required); a blank reason → 400 from the rule.
    no_reason = await client.post(
        "/api/reviews/reassign",
        json={"item_ids": target_ids, "target_role": "technician"},
    )
    assert no_reason.status_code == 422, no_reason.text
    blank_reason = await client.post(
        "/api/reviews/reassign",
        json={"item_ids": target_ids, "target_role": "technician", "reason": "   "},
    )
    assert blank_reason.status_code == 400, blank_reason.text
    # Reassign Bob's items to the technician (Carol) — but Carol is the reviewer, which is
    # allowed: she is not the person under review.
    response = await client.post(
        "/api/reviews/reassign",
        json={
            "item_ids": target_ids,
            "target_role": "technician",
            "reason": "Bob's manager asked for a second opinion",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["reassigned"] == len(target_ids)
    items = await _items(client, campaign["id"])
    for row in items:
        if row["id"] in target_ids:
            assert row["assignee_identity_id"] == carol["id"], row
            assert row["reassignment_reason"] == "Bob's manager asked for a second opinion"
            assert row["reassigned_from_identity_id"] == carol["id"]  # the campaign reviewer
            assert row["reassigned_by"] == "admin"
            assert row["reassigned_at"] is not None
    # Audit entry + in-app notification for the new assignee (who has a login).
    audit = (await client.get("/api/audit?limit=200")).json()
    assert any(row["action"] == "review.reassign" for row in audit["items"])
    await _logout(client)
    await _login_as(client, "carol-login", "carol-pass-1")
    notes = (await client.get("/api/notifications/inbox")).json()
    assert notes["unread"] >= 1, notes
    assert any(row["kind"] == "reassignment" for row in notes["items"]), notes
    # The new assignee decides the reassigned item even when they are *not* the campaign
    # reviewer; the effective assignee rule supersedes the old reviewer-only check.
    await _logout(client)
    await _login(client)
    campaign_b = await _campaign(client, reviewer_id=alice["id"], name="Second campaign")
    items_b = await _items(client, campaign_b["id"])
    bob_item = next(row for row in items_b if row["identity_id"] == bob["id"])
    response = await client.post(
        "/api/reviews/reassign",
        json={
            "item_ids": [bob_item["id"]],
            "target_role": "technician",
            "reason": "Carol owns the joiner/mover/leaver feed",
        },
    )
    assert response.status_code == 200, response.text
    await _create_user(client, "bob-login", "auditor", bob["id"], "bob-pass-123")
    await _logout(client)
    await _login_as(client, "carol-login", "carol-pass-1")
    response = await client.post(
        f"/api/campaigns/{campaign_b['id']}/items/{bob_item['id']}/decide",
        json={"decision": "revoked", "comment": "Leaver: access already removed in the feed"},
    )
    assert response.status_code == 200, response.text
    items_b = await _items(client, campaign_b["id"])
    row = next(r for r in items_b if r["id"] == bob_item["id"])
    assert row["decision"] == "revoked" and row["decided_by"] == "carol-login"
    # Someone who is neither the assignee nor the reviewer is refused.
    other_item = next(
        r for r in items_b if r["decision"] == "pending" and not r["self_review_locked"]
    )
    await _logout(client)
    await _login_as(client, "bob-login", "bob-pass-123")
    response = await client.post(
        f"/api/campaigns/{campaign_b['id']}/items/{other_item['id']}/decide",
        json={"decision": "approved"},
    )
    assert response.status_code == 403, response.text
    assert "assignee" in response.json()["detail"].lower()


async def test_reassign_to_source_owner_and_other(client: AsyncClient):
    await _login(client)
    employees, hr = await _two_sources(client)
    alice, bob, carol = (
        await _identity(client, "Alice"),
        await _identity(client, "Bob"),
        await _identity(client, "Carol"),
    )
    await _set_owner_technician(client, employees, owner=alice["id"], technician=carol["id"])
    await _set_owner_technician(client, hr, owner=alice["id"], technician=carol["id"])
    campaign = await _campaign(client, reviewer_id=bob["id"])
    items = await _items(client, campaign["id"])
    # Bob is the reviewer: his own items were auto-reassigned to Alice (manager), so the
    # remaining pending items are Alice's and Carol's. Alice is the source owner, so her own
    # items cannot go to "source_owner" (that would be self-review); use Carol's instead.
    target = next(row for row in items if row["identity_id"] == carol["id"])
    response = await client.post(
        "/api/reviews/reassign",
        json={
            "item_ids": [target["id"]],
            "target_role": "source_owner",
            "reason": "owner knows this entitlement",
        },
    )
    assert response.status_code == 200, response.text
    items = await _items(client, campaign["id"])
    updated = next(row for row in items if row["id"] == target["id"])
    assert updated["assignee_identity_id"] == alice["id"]
    # "other" must exist and must not be the reviewee.
    missing = await client.post(
        "/api/reviews/reassign",
        json={
            "item_ids": [target["id"]],
            "target_role": "other",
            "target_identity_id": 999999,
            "reason": "x",
        },
    )
    assert missing.status_code == 422, missing.text
    to_reviewee = await client.post(
        "/api/reviews/reassign",
        json={
            "item_ids": [target["id"]],
            "target_role": "other",
            "target_identity_id": carol["id"],
            "reason": "not allowed",
        },
    )
    assert to_reviewee.status_code == 400, to_reviewee.text
    assert "person under review" in to_reviewee.text
    # "other" with a valid, different identity works and is audited with to_role=other.
    other = await client.post(
        "/api/reviews/reassign",
        json={
            "item_ids": [target["id"]],
            "target_role": "other",
            "target_identity_id": alice["id"],
            "reason": "delegate to the owner",
        },
    )
    assert other.status_code == 200, other.text
    items = await _items(client, campaign["id"])
    updated = next(row for row in items if row["id"] == target["id"])
    assert updated["assignee_identity_id"] == alice["id"]
    audit = (await client.get("/api/audit?limit=200")).json()
    entry = next(
        row
        for row in audit["items"]
        if row["action"] == "review.reassign" and str(row["entity_id"]) == str(target["id"])
    )
    assert entry["details"]["to_role"] == "other"


async def test_reassign_permissions_and_history(client: AsyncClient):
    """A non-assignee cannot reassign; the assignee can; history is kept across reassigned items."""
    await _login(client)
    employees, hr = await _two_sources(client)
    alice, bob, carol = (
        await _identity(client, "Alice"),
        await _identity(client, "Bob"),
        await _identity(client, "Carol"),
    )
    await _set_owner_technician(client, employees, owner=alice["id"], technician=carol["id"])
    await _set_owner_technician(client, hr, owner=alice["id"], technician=carol["id"])
    campaign = await _campaign(client, reviewer_id=bob["id"])
    items = await _items(client, campaign["id"])
    target = next(row for row in items if row["identity_id"] == alice["id"])
    # Carol (technician, not an assignee) cannot reassign Bob's queue.
    await _create_user(client, "carol-login", "reviewer", carol["id"], "carol-pass-1")
    await _create_user(client, "bob-login", "reviewer", bob["id"], "bob-pass-1")
    await _logout(client)
    await _login_as(client, "carol-login", "carol-pass-1")
    refused = await client.post(
        "/api/reviews/reassign",
        json={
            "item_ids": [target["id"]],
            "target_role": "technician",
            "reason": "not my queue",
        },
    )
    assert refused.status_code == 403, refused.text
    # Bob (the reviewer / effective assignee) can reassign it.
    await _logout(client)
    await _login_as(client, "bob-login", "bob-pass-1")
    allowed = await client.post(
        "/api/reviews/reassign",
        json={
            "item_ids": [target["id"]],
            "target_role": "technician",
            "reason": "Carol knows this entitlement",
        },
    )
    assert allowed.status_code == 200, allowed.text
    # Reassignment history is available on the item.
    items = await _items(client, campaign["id"])
    updated = next(row for row in items if row["id"] == target["id"])
    assert updated["reassigned_by"] == "bob-login"
    assert updated["reassignment_reason"] == "Carol knows this entitlement"


async def test_bulk_reassign(client: AsyncClient):
    await _login(client)
    employees, hr = await _two_sources(client)
    alice, bob, carol = (
        await _identity(client, "Alice"),
        await _identity(client, "Bob"),
        await _identity(client, "Carol"),
    )
    await _set_owner_technician(client, employees, owner=alice["id"], technician=carol["id"])
    await _set_owner_technician(client, hr, owner=alice["id"], technician=carol["id"])
    campaign = await _campaign(client, reviewer_id=bob["id"])
    items = await _items(client, campaign["id"])
    # Carol is the technician; her own items can never go to her, so they stay out of the bulk.
    ids = [
        row["id"]
        for row in items
        if row["decision"] == "pending" and row["identity_id"] != carol["id"]
    ]
    response = await client.post(
        "/api/reviews/reassign",
        json={"item_ids": ids, "target_role": "technician", "reason": "bulk hand-over"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["reassigned"] == len(ids)
    items = await _items(client, campaign["id"])
    assert all(row["assignee_identity_id"] == carol["id"] for row in items if row["id"] in ids)
    # A bulk set that contains the reviewee is refused as a whole (no partial reassignment).
    carol_items = [row["id"] for row in items if row["identity_id"] == carol["id"]]
    refused = await client.post(
        "/api/reviews/reassign",
        json={
            "item_ids": ids[:1] + carol_items,
            "target_role": "technician",
            "reason": "includes the reviewee",
        },
    )
    assert refused.status_code == 400, refused.text


async def test_reassign_on_the_brief_path_and_campaign_defaults(client: AsyncClient):
    await _login(client)
    employees, _hr = await _two_sources(client)
    alice, bob, carol = (
        await _identity(client, "Alice"),
        await _identity(client, "Bob"),
        await _identity(client, "Carol"),
    )
    await _set_owner_technician(client, employees, owner=alice["id"], technician=carol["id"])
    # A campaign takes ``allow_self_review`` from the routing settings when the payload omits it.
    settings = await client.get("/api/settings/routing")
    assert settings.status_code == 200, settings.text
    assert settings.json()["allow_self_review"] is False
    campaign = await _campaign(client, reviewer_id=bob["id"])
    assert campaign["allow_self_review"] is False
    turned_on = await client.put("/api/settings/routing", json={"allow_self_review": True})
    assert turned_on.status_code == 200, turned_on.text
    try:
        inherited = await _campaign(client, reviewer_id=bob["id"], name="Inherits self-review")
        assert inherited["allow_self_review"] is True
        explicit = await _campaign(
            client, reviewer_id=bob["id"], name="Explicit off", allow_self_review=False
        )
        assert explicit["allow_self_review"] is False
    finally:
        await client.put("/api/settings/routing", json={"allow_self_review": False})

    # The brief's path reassigns exactly like POST /api/reviews/reassign.
    items = await _items(client, campaign["id"])
    target = next(row for row in items if row["identity_id"] != bob["id"])
    response = await client.post(
        f"/api/campaigns/{campaign['id']}/items/reassign",
        json={"item_ids": [target["id"]], "target_role": "technician", "reason": "brief path"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["reassigned"] == 1
    items = await _items(client, campaign["id"])
    moved = next(row for row in items if row["id"] == target["id"])
    assert moved["assignee_identity_id"] == carol["id"]
    assert moved["reassignment_reason"] == "brief path"
    # An item of another campaign is refused under this campaign's path.
    other = await _campaign(client, reviewer_id=carol["id"], name="Other campaign")
    other_items = await _items(client, other["id"])
    foreign = next(row for row in other_items if row["identity_id"] != carol["id"])
    mixed = await client.post(
        f"/api/campaigns/{campaign['id']}/items/reassign",
        json={"item_ids": [foreign["id"]], "target_role": "technician", "reason": "foreign"},
    )
    assert mixed.status_code == 404, mixed.text
    missing = await client.post(
        "/api/campaigns/999999/items/reassign",
        json={"item_ids": [target["id"]], "target_role": "technician", "reason": "no campaign"},
    )
    assert missing.status_code == 404, missing.text


# --------------------------------------------------------------------------------------------
# 4. Remediation tasks
# -------------------------------------------------------------------------------------------


async def _revoke_one(
    client: AsyncClient, campaign: dict[str, Any], identity_name: str, comment: str
) -> int:
    """Revoke the first pending item about ``identity_name`` as the campaign reviewer."""
    identity_id = (await _identity(client, identity_name))["id"]
    items = await _items(client, campaign["id"])
    target = next(
        row for row in items if row["identity_id"] == identity_id and row["decision"] == "pending"
    )
    response = await client.post(
        f"/api/campaigns/{campaign['id']}/items/{target['id']}/decide",
        json={"decision": "revoked", "comment": comment},
    )
    assert response.status_code == 200, response.text
    return target["id"]


async def _tasks(client: AsyncClient, **params: Any) -> dict[str, Any]:
    response = await client.get("/api/remediation", params=params)
    assert response.status_code == 200, response.text
    return response.json()


async def _logins_for(client: AsyncClient, *identities: dict[str, Any]) -> None:
    """Create a reviewer login ``<name>-login`` / ``<name>-pass-1`` for each identity."""
    for identity in identities:
        name = identity["display_name"].lower()
        await _create_user(client, f"{name}-login", "reviewer", identity["id"], f"{name}-pass-1")


async def test_revoke_opens_one_task_per_item_routed_to_technician(client: AsyncClient):
    await _login(client)
    employees, hr = await _two_sources(client)
    alice, bob, carol = (
        await _identity(client, "Alice"),
        await _identity(client, "Bob"),
        await _identity(client, "Carol"),
    )
    await _set_owner_technician(client, employees, owner=alice["id"], technician=carol["id"])
    await _set_owner_technician(client, hr, owner=alice["id"], technician=carol["id"])
    await _logins_for(client, alice, bob, carol)
    campaign = await _campaign(client, reviewer_id=bob["id"])
    item_id = await _revoke_one(client, campaign, "Alice", "No longer in the admins group")
    # A decided item cannot be decided again (no second task, no comment overwrite).
    again = await client.post(
        f"/api/campaigns/{campaign['id']}/items/{item_id}/decide",
        json={"decision": "revoked", "comment": "Changed the wording"},
    )
    assert again.status_code == 409, again.text
    data = await _tasks(client)
    assert data["total"] == 1, data
    task = data["items"][0]
    assert task["campaign_item_id"] == item_id
    assert task["identity_id"] == alice["id"]
    assert task["assignee_identity_id"] == carol["id"]
    assert task["status"] == "open"
    assert task["kind"] == "remove"
    assert task["decided_comment"] == "No longer in the admins group"
    assert task["decided_by"] == "admin"
    assert task["route_used"]["role"] == "technician"
    assert task["route_used"]["roles_tried"] == ["technician"]
    assert task["route_used"]["is_admin_fallback"] is False
    assert task["route_used"]["skipped"] == []
    assert data["counts"]["open"] == 1
    audit = (await client.get("/api/audit?limit=300")).json()
    opened = [row for row in audit["items"] if row["action"] == "remediation.open"]
    assert len(opened) == 1
    # In-app notification to the technician (who has a login) links to the task page.
    await _logout(client)
    await _login_as(client, "carol-login", "carol-pass-1")
    inbox = (await client.get("/api/notifications/inbox")).json()
    note = next(row for row in inbox["items"] if row["kind"] == "remediation_open")
    assert f"/remediation/{task['id']}" in note["link"]
    mine = (await client.get("/api/remediation/my")).json()
    assert [row["id"] for row in mine["tasks"]] == [task["id"]]
    # Carol only sees her own tasks in the list; the admin sees everything.
    assert (await _tasks(client))["total"] == 1
    # The task page payload carries what to remove.
    page = (await client.get(f"/api/remediation/{task['id']}")).json()
    assert page["identity_name"] == "Alice"
    assert {account["native_id"] for account in page["accounts"]} == {"1"}
    # Each account names the source it lives on, so a technician with two connectors
    # that both have a row "1" knows which system to fix.
    (account,) = page["accounts"]
    assert account["source_name"] == "Employees" == page["source_name"]
    assert account["source_id"] == page["source_id"]
    assert account["account_name"] and account["id"]
    assert {"display_name", "email", "attributes"} <= set(account)
    assert page["entitlement_name"] == "admins"
    assert page["campaign_id"] == campaign["id"]
    assert page["campaign_name"] == campaign["name"]


async def test_admin_fallback_task_notifies_admins_at_once_and_tracks_them(client: AsyncClient):
    await _login(client)
    employees, _hr = await _two_sources(client)
    bob = await _identity(client, "Bob")
    # No owner, no technician and no default → the administrator fallback.
    await _set_owner_technician(client, employees, owner=None, technician=None)
    await client.put("/api/settings/routing", json={"default_technician_identity_id": None})
    campaign = await _campaign(client, reviewer_id=bob["id"])
    item_id = await _revoke_one(client, campaign, "Alice", "Fallback to the admins")
    task = (await _tasks(client))["items"][0]
    assert task["campaign_item_id"] == item_id
    assert task["assignee_identity_id"] is None
    assert task["route_used"]["role"] == "administrator"
    assert task["route_used"]["identity_id"] is None
    # The open notice reaches every administrator's inbox now, not on the next scan tick.
    inbox = (await client.get("/api/notifications/inbox")).json()
    note = next(row for row in inbox["items"] if row["kind"] == "remediation_open")
    assert f"/remediation/{task['id']}" in note["link"]
    states = (
        await client.get("/api/notifications/states?event_key=remediation_open&open=true")
    ).json()
    mine = [
        row
        for row in states["items"]
        if row["reference_id"] == task["id"] and row["recipient_username"] == "admin"
    ]
    assert len(mine) == 1 and mine[0]["occurrence"] == 1
    # The scan does not send the first occurrence a second time (the campaign reminder is
    # a different policy and may fire).
    scan = (await client.post("/api/notifications/scan")).json()
    assert scan["tasks"] == 1, scan
    inbox = (await client.get("/api/notifications/inbox")).json()
    notes = [
        row
        for row in inbox["items"]
        if row["kind"] == "remediation_open" and f"/remediation/{task['id']}" in row["link"]
    ]
    assert len(notes) == 1, notes


async def test_max_open_per_identity_skips_a_full_assignee(client: AsyncClient):
    await _login(client)
    employees, _hr = await _two_sources(client)
    alice, bob, carol = (
        await _identity(client, "Alice"),
        await _identity(client, "Bob"),
        await _identity(client, "Carol"),
    )
    await _set_owner_technician(client, employees, owner=alice["id"], technician=carol["id"])
    campaign = await _campaign(
        client, reviewer_id=bob["id"], revoke_route=["technician", "administrator"]
    )
    capped = await client.put("/api/settings/routing", json={"max_open_per_identity": 1})
    assert capped.status_code == 200, capped.text
    # Carol may hold one task. Alice's revoke (Carol is her technician) takes that slot…
    await _revoke_one(client, campaign, "Alice", "one")
    data = await _tasks(client)
    first = data["items"][0]
    assert first["assignee_identity_id"] == carol["id"]
    assert first["route_used"]["skipped"] == []
    # …so Bob's revoke falls through to administrators, with the reason recorded.
    await _revoke_one(client, campaign, "Bob", "two")
    data = await _tasks(client)
    assert data["total"] == 2, data
    overflow = next(row for row in data["items"] if row["id"] != first["id"])
    assert overflow["assignee_identity_id"] is None
    assert overflow["route_used"]["role"] == "administrator"
    # "administrator" is named in the route, so this is not the fallback row.
    assert overflow["route_used"]["is_admin_fallback"] is False
    assert overflow["route_used"]["skipped"] == [
        {"role": "technician", "reason": "already has the maximum open tasks"}
    ]
    # A manual reassign onto a full assignee is refused with a clear sentence, not silently moved.
    refused = await client.post(
        f"/api/remediation/{overflow['id']}/reassign",
        json={"target_role": "technician", "reason": "back to Carol"},
    )
    assert refused.status_code == 400, refused.text
    assert refused.json()["detail"].startswith("That person already has the maximum")
    # Raising the limit lets the same reassign through.
    raised = await client.put("/api/settings/routing", json={"max_open_per_identity": 5})
    assert raised.status_code == 200, raised.text
    allowed = await client.post(
        f"/api/remediation/{overflow['id']}/reassign",
        json={"target_role": "technician", "reason": "back to Carol"},
    )
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["assignee_identity_id"] == carol["id"]


async def test_mark_done_refused_for_the_identity_and_requires_note(client: AsyncClient):
    await _login(client)
    employees, hr = await _two_sources(client)
    alice, bob, carol = (
        await _identity(client, "Alice"),
        await _identity(client, "Bob"),
        await _identity(client, "Carol"),
    )
    await _set_owner_technician(client, employees, owner=alice["id"], technician=carol["id"])
    await _set_owner_technician(client, hr, owner=alice["id"], technician=carol["id"])
    await _logins_for(client, alice, bob, carol)
    campaign = await _campaign(client, reviewer_id=bob["id"])
    await _revoke_one(client, campaign, "Alice", "Left the admins group")
    task = (await _tasks(client))["items"][0]
    # Note required.
    no_note = await client.post(f"/api/remediation/{task['id']}/done", json={"note": "  "})
    assert no_note.status_code == 400, no_note.text
    # A stranger (Bob) is not the assignee.
    await _logout(client)
    await _login_as(client, "bob-login", "bob-pass-1")
    refused = await client.post(f"/api/remediation/{task['id']}/done", json={"note": "I did it"})
    assert refused.status_code == 403, refused.text
    await _logout(client)
    # Alice holds the access: she may never mark it removed herself (admin or not).
    await _login_as(client, "alice-login", "alice-pass-1")
    own = await client.post(
        f"/api/remediation/{task['id']}/done", json={"note": "I removed it myself"}
    )
    assert own.status_code == 403, own.text
    assert own.json()["code"] == "self_remediation_requires_override"
    # The technician completes it.
    await _logout(client)
    await _login_as(client, "carol-login", "carol-pass-1")
    done = await client.post(
        f"/api/remediation/{task['id']}/done", json={"note": "Removed from the admins group"}
    )
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "done"
    assert done.json()["done_by"] == "carol-login"
    assert done.json()["verification"] == "pending"
    await _logout(client)
    await _login(client)
    audit = (await client.get("/api/audit?limit=300")).json()
    assert any(row["action"] == "remediation.done" for row in audit["items"])


async def test_sync_verification_detected_and_still_present(client: AsyncClient):
    await _login(client)
    employees, hr = await _two_sources(client)
    alice, bob, carol = (
        await _identity(client, "Alice"),
        await _identity(client, "Bob"),
        await _identity(client, "Carol"),
    )
    await _set_owner_technician(client, employees, owner=alice["id"], technician=carol["id"])
    await _set_owner_technician(client, hr, owner=alice["id"], technician=carol["id"])
    await _create_user(client, "carol-login", "auditor", carol["id"], "carol-pass-1")
    await _create_user(client, "alice-login", "auditor", alice["id"], "alice-pass-1")
    campaign = await _campaign(client, reviewer_id=bob["id"])
    await _revoke_one(client, campaign, "Alice", "Left the admins group")
    task = (await _tasks(client))["items"][0]
    assert task["verification"] == "pending"
    # Upload an Employees file where Alice no longer has the group: the sync-end hook
    # detects the removal on the open task.
    removed = EMPLOYEES.replace(
        "1,Alice,alice@example.com,,Engineering,admins", "1,Alice,alice@example.com,,Engineering,"
    )
    uploaded = await client.post(
        f"/api/sources/{employees['id']}/upload",
        files={"file": ("employees.csv", removed.encode(), "text/csv")},
    )
    assert uploaded.status_code == 202, uploaded.text
    after = (await client.get(f"/api/remediation/{task['id']}")).json()
    assert after["status"] == "detected", after
    assert after["verification"] == "removed"
    assert after["detected_at"] is not None
    audit = (await client.get("/api/audit?limit=300")).json()
    assert any(row["action"] == "remediation.detected" for row in audit["items"])
    # detected tasks cannot be marked done anymore.
    late = await client.post(f"/api/remediation/{task['id']}/done", json={"note": "too late"})
    assert late.status_code == 409, late.text
    # Second scenario: a done task whose access is still there after a sync.
    await _revoke_one(client, campaign, "Carol", "No longer an admin")
    task2 = (await _tasks(client, status="open"))["items"][0]
    await client.post(f"/api/remediation/{task2['id']}/done", json={"note": "Claim removed"})
    # HR feed still lists Carol with admins → still present.
    uploaded = await client.post(
        f"/api/sources/{hr['id']}/upload",
        files={"file": ("hr.csv", HR_FEED.encode(), "text/csv")},
    )
    assert uploaded.status_code == 202, uploaded.text
    flagged = (await client.get(f"/api/remediation/{task2['id']}")).json()
    assert flagged["status"] == "done"
    assert flagged["verification"] == "still_present"
    audit = (await client.get("/api/audit?limit=300")).json()
    assert any(row["action"] == "remediation.still_present" for row in audit["items"])
    # The technician is told for both outcomes (mail + in-app when the login exists).
    messages = (await client.get("/api/email/messages?limit=50")).json()
    assert any(
        row["template_key"] == "policy_message" and "Still present" in row["subject"]
        for row in messages["items"]
    ), messages
    assert any("Verified" in row["subject"] for row in messages["items"]), messages
    await _logout(client)
    await _login_as(client, "carol-login", "carol-pass-1")
    notes = (await client.get("/api/notifications/inbox?limit=50")).json()
    assert any(row["kind"] == "remediation_detected" for row in notes["items"]), notes
    # Task 2 is about Carol, so routing skipped her: the source owner (Alice) got it.
    await _logout(client)
    await _login_as(client, "alice-login", "alice-pass-1")
    notes = (await client.get("/api/notifications/inbox?limit=50")).json()
    assert any(row["kind"] == "remediation_still_present" for row in notes["items"]), notes


async def test_backfill_idempotent_and_cancel_reassign(client: AsyncClient):
    await _login(client)
    employees, hr = await _two_sources(client)
    alice, bob, carol = (
        await _identity(client, "Alice"),
        await _identity(client, "Bob"),
        await _identity(client, "Carol"),
    )
    await _set_owner_technician(client, employees, owner=alice["id"], technician=carol["id"])
    await _set_owner_technician(client, hr, owner=alice["id"], technician=carol["id"])
    await _logins_for(client, alice, bob, carol)
    campaign = await _campaign(client, reviewer_id=bob["id"])
    await _revoke_one(client, campaign, "Alice", "Left the admins group")
    task = (await _tasks(client))["items"][0]
    # Backfill is idempotent (the task already exists) and admin-only.
    first = await client.post(f"/api/remediation/backfill?campaign_id={campaign['id']}")
    assert first.status_code == 200, first.text
    assert first.json() == {"opened": 0, "scanned": 1}, first.text
    await _logout(client)
    await _login_as(client, "carol-login", "carol-pass-1")
    forbidden = await client.post("/api/remediation/backfill")
    assert forbidden.status_code == 403, forbidden.text
    # Reassign to the source owner (Alice is the identity → refused; use "other" → Alice is
    # still the identity, so use the manager role: Alice has no manager → pick other=Bob).
    re = await client.post(
        f"/api/remediation/{task['id']}/reassign",
        json={"target_role": "other", "target_identity_id": alice["id"], "reason": "nope"},
    )
    assert re.status_code == 400, re.text
    re = await client.post(
        f"/api/remediation/{task['id']}/reassign",
        json={"target_role": "other", "target_identity_id": bob["id"], "reason": "Bob takes it"},
    )
    assert re.status_code == 200, re.text
    assert re.json()["assignee_identity_id"] == bob["id"]
    await _logout(client)
    await _login(client)
    cancelled = await client.post(
        f"/api/remediation/{task['id']}/cancel", json={"note": "Access is needed after all"}
    )
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"
    assert cancelled.json()["cancel_note"] == "Access is needed after all"


async def test_remediation_csv_rbac_and_dashboard_counts(client: AsyncClient):
    await _login(client)
    employees, hr = await _two_sources(client)
    alice, bob, carol = (
        await _identity(client, "Alice"),
        await _identity(client, "Bob"),
        await _identity(client, "Carol"),
    )
    await _set_owner_technician(client, employees, owner=alice["id"], technician=carol["id"])
    await _set_owner_technician(client, hr, owner=alice["id"], technician=carol["id"])
    await _logins_for(client, alice, bob, carol)
    campaign = await _campaign(client, reviewer_id=bob["id"])
    await _revoke_one(client, campaign, "Alice", "Left the admins group")
    csv_response = await client.get("/api/remediation/export.csv")
    assert csv_response.status_code == 200, csv_response.text
    lines = csv_response.text.strip().splitlines()
    header = lines[0].split(",")
    assert header[0] == "id"
    assert {
        "status",
        "identity",
        "entitlement",
        "source",
        "assignee",
        "route",
        "decided_comment",
        "verification",
    } <= set(header)
    assert len(lines) == 2
    # Auditor may export; a plain reviewer gets only their own rows (none here).
    await _create_user(client, "aud", "auditor", None, "aud-pass-1")
    await _logout(client)
    await _login_as(client, "aud", "aud-pass-1")
    assert (await client.get("/api/remediation/export.csv")).status_code == 200
    assert (await _tasks(client))["total"] == 1
    await _logout(client)
    await _login_as(client, "bob-login", "bob-pass-1")
    assert (await _tasks(client))["total"] == 0
    assert (await client.get("/api/remediation/export.csv")).status_code == 200
    await _logout(client)
    await _login(client)
    dashboard = (await client.get("/api/dashboard")).json()
    assert dashboard["kpis"]["open_remediation"]["value"] == 1
    assert dashboard["kpis"]["overdue_tasks"]["value"] == 0


# --------------------------------------------------------------------------------------------
# 5. Notification policies, templates, reminder states, bell
# -------------------------------------------------------------------------------------------

from sqlalchemy import select  # noqa: E402

import app.db as app_db  # noqa: E402
from app.models.campaign import Campaign  # noqa: E402
from app.models.notifications import ReminderState  # noqa: E402

SEEDED = {
    "certification_review_pending": (7, "days", None, None),
    "certification_overdue": (1, "days", None, 1),
    "remediation_open": (3, "days", None, 3),
    "reassignment": (1, "days", 1, None),
    "remediation_detected": (1, "days", 1, None),
    "remediation_still_present": (1, "days", 1, None),
    "self_approval_override_pending": (2, "days", 10, 3),
    "access_request_approval_pending": (2, "days", 10, 3),
    "access_request_fulfilment_pending": (2, "days", 10, 3),
    # Phase L: the lifecycle_event notification policy is seeded so an automation rule's
    # ``notify`` action has a template + policy to render against.
    "lifecycle_event": (1, "days", 1, None),
    # Phase N: the one-off time-bound access outcomes.
    "request_activated": (1, "days", 1, None),
    "request_expired": (1, "days", 1, None),
    # Phase P: the one-off "your stage is ready" nudge to the next stage's reviewer.
    "campaign_stage_ready": (1, "days", 1, None),
}


async def _open_task(client: AsyncClient) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Two sources, owner/technician mapped, logins for Alice/Bob/Carol, one open task for Carol."""
    await _login(client)
    employees, hr = await _two_sources(client)
    alice, bob, carol = (
        await _identity(client, "Alice"),
        await _identity(client, "Bob"),
        await _identity(client, "Carol"),
    )
    await _set_owner_technician(client, employees, owner=alice["id"], technician=carol["id"])
    await _set_owner_technician(client, hr, owner=alice["id"], technician=carol["id"])
    await _logins_for(client, alice, bob, carol)
    campaign = await _campaign(client, reviewer_id=bob["id"])
    await _revoke_one(client, campaign, "Alice", "Left the admins group")
    return (await _tasks(client))["items"][0], campaign, carol


async def _policy_rows(client: AsyncClient) -> dict[str, dict[str, Any]]:
    rows = (await client.get("/api/notifications/policies")).json()
    return {row["event_key"]: row for row in rows}


async def _backdate_states(minutes: float = 2) -> None:
    """Make every open reminder state due now (frozen clock instead of sleeping)."""
    moment = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=minutes)
    async with app_db.SessionLocal() as db:
        for row in (await db.execute(select(ReminderState))).scalars():
            row.next_due_at = moment
        await db.commit()


async def test_policies_seeded_defaults_roundtrip_reset_audit(client: AsyncClient):
    await _open_task(client)
    rows = await _policy_rows(client)
    assert set(rows) == set(SEEDED)
    for key, (every, unit, max_repeats, escalate) in SEEDED.items():
        assert rows[key]["repeat_every"] == every, key
        assert rows[key]["repeat_unit"] == unit, key
        assert rows[key]["max_repeats"] == max_repeats, key
        assert rows[key]["escalate_after_repeats"] == escalate, key
        assert rows[key]["enabled"] is True, key
        assert "{link}" not in rows[key]["intro_text"]  # the link is appended, not a placeholder
    payload = {
        "enabled": True,
        "repeat_every": 1,
        "repeat_unit": "minutes",
        "max_repeats": 4,
        "escalate_after_repeats": 2,
        "subject": "Custom {item_name}",
        "intro_text": "Custom intro for {identity_name}",
    }
    updated = await client.put("/api/notifications/policies/remediation_open", json=payload)
    assert updated.status_code == 200, updated.text
    assert updated.json()["repeat_every"] == 1
    assert updated.json()["repeat_unit"] == "minutes"
    assert updated.json()["repeat_label"] == "every 1 minute"
    audit = (await client.get("/api/audit?action=notification.policy_update")).json()
    assert audit["total"] >= 1
    bad = await client.put(
        "/api/notifications/policies/remediation_open",
        json={**payload, "max_repeats": 2, "escalate_after_repeats": 3},
    )
    assert bad.status_code == 422, bad.text
    crlf = await client.put(
        "/api/notifications/policies/remediation_open", json={**payload, "subject": "a\r\nb"}
    )
    assert crlf.status_code == 422, crlf.text
    one = await client.post("/api/notifications/policies/remediation_open/reset")
    assert one.status_code == 200
    assert one.json()["repeat_every"] == 3
    await client.put(
        "/api/notifications/policies/certification_overdue",
        json={**payload, "subject": "x", "intro_text": "y"},
    )
    all_rows = await client.post("/api/notifications/policies/reset")
    assert all_rows.status_code == 200
    assert {r["event_key"]: r["repeat_every"] for r in all_rows.json()}[
        "certification_overdue"
    ] == 1
    # Anyone signed in may read; only admins may write.
    await _logout(client)
    await _login_as(client, "bob-login", "bob-pass-1")
    assert (await client.get("/api/notifications/policies")).status_code == 200
    refused = await client.put("/api/notifications/policies/remediation_open", json=payload)
    assert refused.status_code == 403


async def test_templates_render_reset_and_update(client: AsyncClient):
    await _login(client)
    rows = (await client.get("/api/notifications/templates")).json()
    assert {row["event_key"] for row in rows} == set(SEEDED)
    remediation = next(r for r in rows if r["event_key"] == "remediation_open")
    assert "Remove the access" in remediation["intro_text"]
    updated = await client.put(
        "/api/notifications/templates/remediation_open",
        json={"subject": "Please {item_name}", "intro_text": "Hi {recipient_name}"},
    )
    assert updated.status_code == 200, updated.text
    preview = await client.post(
        "/api/notifications/preview",
        json={"subject": "Reminder {occurrence}: {item_name}", "intro_text": "{link}"},
    )
    assert preview.status_code == 200
    assert preview.json() == {
        "subject": "Reminder 2: Admin Portal",
        "intro": "http://localhost:8095/reviews",
        "intro_html": "http://localhost:8095/reviews",
    }
    reset = await client.post("/api/notifications/templates/reset")
    assert reset.status_code == 200
    again = next(r for r in reset.json() if r["event_key"] == "remediation_open")
    assert again["intro_text"] == remediation["intro_text"]
    audit = (await client.get("/api/audit?action=notification.template_update")).json()
    assert audit["total"] >= 1


async def test_reminder_repeat_schedule_and_close_on_action(client: AsyncClient):
    task, campaign, carol = await _open_task(client)
    states = (
        await client.get("/api/notifications/states?event_key=remediation_open&open=true")
    ).json()
    assert states["total"] == 1
    state = states["items"][0]
    assert state["event_key"] == "remediation_open"
    assert state["reference_type"] == "remediation_task"
    assert state["reference_id"] == task["id"]
    assert state["recipient_username"] == "carol-login"
    assert state["occurrence"] == 1
    assert state["next_due_at"] > state["last_sent_at"]
    first = await client.post("/api/notifications/scan")
    assert first.status_code == 200, first.text
    # Nothing is due yet for the task: its state is unchanged by the scan.
    after = (await client.get("/api/notifications/states?event_key=remediation_open")).json()
    assert after["items"][0]["occurrence"] == 1
    policy = (await _policy_rows(client))["remediation_open"]
    changed = await client.put(
        "/api/notifications/policies/remediation_open",
        json={
            "enabled": True,
            "repeat_every": 1,
            "repeat_unit": "minutes",
            "max_repeats": policy["max_repeats"],
            "escalate_after_repeats": 2,
            "subject": policy["subject"],
            "intro_text": policy["intro_text"],
        },
    )
    assert changed.status_code == 200, changed.text
    await _backdate_states()
    second = await client.post("/api/notifications/scan")
    assert second.json()["sent"] >= 1, second.text
    states = (await client.get("/api/notifications/states?event_key=remediation_open")).json()
    assert states["items"][0]["occurrence"] == 2
    idle = await client.post("/api/notifications/scan")
    assert idle.status_code == 200
    still = (await client.get("/api/notifications/states?event_key=remediation_open")).json()
    assert still["items"][0]["occurrence"] == 2  # idempotent within the interval
    outbox = (await client.get("/api/email/messages?limit=200")).json()
    reminder = next(
        m
        for m in outbox["items"]
        if m["reference_id"] == str(task["id"]) and "Reminder" in m["subject"]
    )
    detail = (await client.get(f"/api/email/messages/{reminder['id']}")).json()
    assert "/remediation/" in detail["body_text"]
    assert "reminder 1" in detail["body_text"]
    await _logout(client)
    await _login_as(client, "carol-login", "carol-pass-1")
    inbox = (await client.get("/api/notifications/inbox?unread_only=true")).json()
    reminders = [n for n in inbox["items"] if n["kind"] == "remediation_open"]
    assert len(reminders) == 2
    assert f"/remediation/{task['id']}" in reminders[0]["link"]
    marked = await client.post("/api/notifications/read", json={"ids": [reminders[0]["id"]]})
    assert marked.json()["unread"] == 1
    done = await client.post(
        f"/api/remediation/{task['id']}/done", json={"note": "Removed from admins"}
    )
    assert done.status_code == 200, done.text
    await _logout(client)
    await _login(client)
    async with app_db.SessionLocal() as db:
        row = await db.get(ReminderState, state["id"])
        assert row is not None and row.closed_at is not None
    third = await client.post("/api/notifications/scan")
    assert third.status_code == 200
    assert (
        await client.get("/api/notifications/states?event_key=remediation_open&open=true")
    ).json()["total"] == 0


async def test_max_repeats_stop_and_escalation_to_admins(client: AsyncClient):
    task, campaign, carol = await _open_task(client)
    policy = (await _policy_rows(client))["remediation_open"]
    changed = await client.put(
        "/api/notifications/policies/remediation_open",
        json={
            "enabled": True,
            "repeat_every": 1,
            "repeat_unit": "minutes",
            "max_repeats": 3,
            "escalate_after_repeats": 2,
            "subject": policy["subject"],
            "intro_text": policy["intro_text"],
        },
    )
    assert changed.status_code == 200, changed.text

    def _task_states(payload: dict[str, Any]) -> dict[str, int]:
        return {
            row["recipient_username"]: row["occurrence"]
            for row in payload["items"]
            if row["event_key"] == "remediation_open"
        }

    # Occurrence 2 reaches the escalation threshold → administrators are notified too.
    await _backdate_states()
    second = (await client.post("/api/notifications/scan")).json()
    assert second["escalations"] >= 1, second
    assert _task_states((await client.get("/api/notifications/states")).json()) == {
        "carol-login": 2,
        "admin": 2,
    }
    # Occurrence 3: the last one for both (max_repeats = 3).
    await _backdate_states()
    await client.post("/api/notifications/scan")
    assert _task_states((await client.get("/api/notifications/states")).json()) == {
        "carol-login": 3,
        "admin": 3,
    }
    # Occurrence 4 would exceed max_repeats for both: nothing more is sent.
    await _backdate_states()
    fourth = (await client.post("/api/notifications/scan")).json()
    assert fourth["escalations"] == 0, fourth
    assert _task_states((await client.get("/api/notifications/states")).json()) == {
        "carol-login": 3,
        "admin": 3,
    }
    escalated = [
        row
        for row in (await client.get("/api/notifications/states")).json()["items"]
        if row["event_key"] == "remediation_open"
    ]
    assert all(row["escalated_at"] is not None for row in escalated)


async def test_campaign_reminders_per_assignee_and_policy_override(client: AsyncClient):
    await _login(client)
    await _two_sources(client)
    alice, bob, carol = (
        await _identity(client, "Alice"),
        await _identity(client, "Bob"),
        await _identity(client, "Carol"),
    )
    await _logins_for(client, alice, bob, carol)
    campaign = await _campaign(client, reviewer_id=bob["id"])
    states = (
        await client.get("/api/notifications/states?event_key=certification_review_pending")
    ).json()
    # Bob reviews Alice/Carol; his own items were auto-reassigned to Alice: one state each.
    assert {row["recipient_username"] for row in states["items"]} == {"bob-login", "alice-login"}
    assert {row["reference_type"] for row in states["items"]} == {"campaign"}
    bob_state = next(row for row in states["items"] if row["recipient_username"] == "bob-login")
    assert bob_state["reference_id"] == campaign["id"]
    outbox = (await client.get("/api/email/messages?limit=200")).json()
    launch = next(
        m
        for m in outbox["items"]
        if m["template_key"] == "policy_message"
        and m["reference_id"] == str(campaign["id"])
        and "bob-login@example.com" in m["to"]
        and "waiting for your decision" in m["subject"]
    )
    detail = (await client.get(f"/api/email/messages/{launch['id']}")).json()
    assert f"/reviews?campaign_id={campaign['id']}" in detail["body_text"]
    assert "Hello Bob" in detail["body_text"]
    # Past due → certification_overdue (escalate after 1 → administrators too).
    now = datetime.now(UTC).replace(tzinfo=None)
    async with app_db.SessionLocal() as db:
        row = await db.get(Campaign, campaign["id"])
        assert row is not None
        row.due_at = now - timedelta(days=1)
        for st in (
            await db.execute(
                select(ReminderState).where(
                    ReminderState.event_key == "certification_review_pending"
                )
            )
        ).scalars():
            st.closed_at = now
        await db.commit()
    scan = (await client.post("/api/notifications/scan")).json()
    assert scan["sent"] >= 2, scan  # bob + admin (escalate after 1)
    overdue = (await client.get("/api/notifications/states?event_key=certification_overdue")).json()
    assert {row["recipient_username"] for row in overdue["items"]} == {
        "bob-login",
        "alice-login",
        "admin",
    }
    # Deciding every item closes the campaign states (close on action).
    for item in await _items(client, campaign["id"]):
        await client.post(
            f"/api/campaigns/{campaign['id']}/items/{item['id']}/decide",
            json={"decision": "approved", "comment": "ok"},
        )
    await client.post("/api/notifications/scan")
    overdue_states = (
        await client.get("/api/notifications/states?event_key=certification_overdue&open=true")
    ).json()
    assert overdue_states["total"] == 0
