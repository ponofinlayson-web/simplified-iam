"""Certification campaign tests: generation, lifecycle, decisions, queue, export, permissions."""

from __future__ import annotations

import pytest
from httpx import AsyncClient

pytestmark = pytest.mark.asyncio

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


async def seed_two_sources(ac: AsyncClient) -> dict:
    """Two sources: Alice (admins+devs) on source 1, Bob (contractors) on source 2."""
    created = await ac.post("/api/sources", json=SOURCE_PAYLOAD)
    assert created.status_code == 201, created.text
    first = created.json()
    response = await ac.post(
        f"/api/sources/{first['id']}/upload",
        files={
            "file": (
                "employees.csv",
                b"id,name,email,groups\n1,Alice,alice@example.com,admins;devs\n",
                "text/csv",
            )
        },
    )
    assert response.status_code == 202, response.text
    created = await ac.post("/api/sources", json={**SOURCE_PAYLOAD, "name": "Contractors"})
    assert created.status_code == 201, created.text
    second = created.json()
    response = await ac.post(
        f"/api/sources/{second['id']}/upload",
        files={
            "file": (
                "contractors.csv",
                b"id,name,email,groups\n1,Bob,bob@example.com,contractors\n",
                "text/csv",
            )
        },
    )
    assert response.status_code == 202, response.text
    return {"first": first, "second": second}


async def create_draft(ac: AsyncClient, **overrides) -> dict:
    identities = (await ac.get("/api/identities")).json()["items"]
    payload = {"name": "Q1 access review", "reviewer_identity_id": identities[0]["id"]}
    payload.update(overrides)
    response = await ac.post("/api/campaigns", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def test_campaign_full_lifecycle_and_autocomplete(admin_client: AsyncClient):
    await seed_two_sources(admin_client)
    campaign = await create_draft(admin_client)
    assert campaign["status"] == "draft"
    assert campaign["metrics"]["total"] == 0

    early = await admin_client.post(f"/api/campaigns/{campaign['id']}/start")
    assert early.status_code == 409
    assert "Generate" in early.json()["detail"]

    generated = await admin_client.post(f"/api/campaigns/{campaign['id']}/generate")
    assert generated.status_code == 200, generated.text
    body = generated.json()
    assert body["generated"] == 3, body
    assert body["total"] == 3

    started = await admin_client.post(f"/api/campaigns/{campaign['id']}/start")
    assert started.status_code == 200
    assert started.json()["status"] == "active"

    items = (await admin_client.get(f"/api/campaigns/{campaign['id']}/items")).json()
    assert items["total"] == 3

    for item in items["items"][:2]:
        decided = await admin_client.post(
            f"/api/campaigns/{campaign['id']}/items/{item['id']}/decide",
            json={"decision": "approved"},
        )
        assert decided.status_code == 200, decided.text

    last = items["items"][2]
    no_comment = await admin_client.post(
        f"/api/campaigns/{campaign['id']}/items/{last['id']}/decide",
        json={"decision": "revoked"},
    )
    assert no_comment.status_code == 400
    assert "comment" in no_comment.json()["detail"].lower()

    revoked = await admin_client.post(
        f"/api/campaigns/{campaign['id']}/items/{last['id']}/decide",
        json={"decision": "revoked", "comment": "Left the project"},
    )
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["status"] == "completed"
    assert revoked.json()["metrics"]["approved"] == 2
    assert revoked.json()["metrics"]["revoked"] == 1
    assert revoked.json()["metrics"]["completion_percent"] == 100.0

    again = await admin_client.post(
        f"/api/campaigns/{campaign['id']}/items/{items['items'][0]['id']}/decide",
        json={"decision": "approved"},
    )
    assert again.status_code == 409

    audit = (await admin_client.get("/api/audit")).json()["items"]
    assert any(row["action"] == "campaign_decision" for row in audit)


async def test_regenerate_is_idempotent_and_keeps_decisions(admin_client: AsyncClient):
    await seed_two_sources(admin_client)
    campaign = await create_draft(admin_client)
    first = await admin_client.post(f"/api/campaigns/{campaign['id']}/generate")
    assert first.json()["generated"] == 3
    second = await admin_client.post(f"/api/campaigns/{campaign['id']}/generate")
    assert second.json()["generated"] == 0
    assert second.json()["total"] == 3

    await admin_client.post(f"/api/campaigns/{campaign['id']}/start")
    items = (await admin_client.get(f"/api/campaigns/{campaign['id']}/items")).json()["items"]
    await admin_client.post(
        f"/api/campaigns/{campaign['id']}/items/{items[0]['id']}/decide",
        json={"decision": "approved"},
    )
    third = await admin_client.post(f"/api/campaigns/{campaign['id']}/generate")
    assert third.status_code == 200, third.text
    assert third.json()["generated"] == 0
    assert third.json()["total"] == 3
    decisions = {
        item["decision"]
        for item in (await admin_client.get(f"/api/campaigns/{campaign['id']}/items")).json()[
            "items"
        ]
    }
    assert "approved" in decisions


async def test_scope_filters_items(admin_client: AsyncClient):
    seeded = await seed_two_sources(admin_client)
    campaign = await create_draft(
        admin_client, scope={"all_sources": False, "source_ids": [seeded["second"]["id"]]}
    )
    result = await admin_client.post(f"/api/campaigns/{campaign['id']}/generate")
    assert result.json()["generated"] == 1, result.text
    items = (await admin_client.get(f"/api/campaigns/{campaign['id']}/items")).json()["items"]
    assert items[0]["entitlement_name"] == "contractors"


async def test_cancel_then_reopen_to_draft(admin_client: AsyncClient):
    await seed_two_sources(admin_client)
    campaign = await create_draft(admin_client)
    await admin_client.post(f"/api/campaigns/{campaign['id']}/generate")
    cancelled = await admin_client.post(f"/api/campaigns/{campaign['id']}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert cancelled.json()["completed_at"] is not None

    reopened = await admin_client.post(f"/api/campaigns/{campaign['id']}/reopen")
    assert reopened.status_code == 200
    assert reopened.json()["status"] == "draft"
    assert reopened.json()["completed_at"] is None

    renamed = await admin_client.put(
        f"/api/campaigns/{campaign['id']}", json={"name": "Renamed review"}
    )
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Renamed review"


async def test_reviewer_isolation_and_queue(client: AsyncClient, seeded_db):
    from tests.conftest import login

    await login(client)
    await seed_two_sources(client)
    identities = (await client.get("/api/identities")).json()["items"]
    # A reviewer login linked to an identity, so campaigns can be assigned to it.
    created = await client.post(
        "/api/users",
        json={
            "username": "reviewer",
            "email": "reviewer@example.com",
            "password": "reviewer-password",
            "role": "reviewer",
            "identity_id": identities[0]["id"],
        },
    )
    assert created.status_code == 201, created.text

    mine = await create_draft(client, reviewer_identity_id=identities[0]["id"])
    theirs = await create_draft(client, reviewer_identity_id=identities[1]["id"])
    for campaign in (mine, theirs):
        await client.post(f"/api/campaigns/{campaign['id']}/generate")
        await client.post(f"/api/campaigns/{campaign['id']}/start")

    await client.post("/api/auth/logout")
    await login(client, "reviewer", "reviewer-password")
    queue = (await client.get("/api/reviews/queue")).json()
    assert queue["total"] == 3, queue  # only the campaign assigned to this reviewer
    assert all(row["campaign_id"] == mine["id"] for row in queue["items"])
    assert queue["items"][0]["item"]["identity_name"] == "Alice"
    assert queue["items"][0]["item"]["source_name"] == "Employees"

    counts = (await client.get("/api/reviews/counts")).json()
    assert counts == {"pending": 3, "campaigns": 1, "due_soon": 0}

    # The reviewer may decide their own campaign...
    own_item = queue["items"][0]["item"]["id"]
    approved = await client.post(
        f"/api/campaigns/{mine['id']}/items/{own_item}/decide", json={"decision": "approved"}
    )
    assert approved.status_code == 200, approved.text

    # ...but not somebody else's.
    await client.post("/api/auth/logout")
    await login(client)
    foreign_items = (await client.get(f"/api/campaigns/{theirs['id']}/items")).json()["items"]
    await client.post("/api/auth/logout")
    await login(client, "reviewer", "reviewer-password")
    forbidden = await client.post(
        f"/api/campaigns/{theirs['id']}/items/{foreign_items[0]['id']}/decide",
        json={"decision": "approved"},
    )
    assert forbidden.status_code == 403

    # Admins may decide anywhere.
    await client.post("/api/auth/logout")
    await login(client)
    admin_decided = await client.post(
        f"/api/campaigns/{theirs['id']}/items/{foreign_items[0]['id']}/decide",
        json={"decision": "approved"},
    )
    assert admin_decided.status_code == 200, admin_decided.text


async def test_auditor_and_anonymous_permissions(client: AsyncClient, seeded_db):
    from tests.conftest import login

    await login(client)
    await seed_two_sources(client)
    campaign = await create_draft(client)
    await client.post(f"/api/campaigns/{campaign['id']}/generate")
    await client.post(f"/api/campaigns/{campaign['id']}/start")
    auditor = await client.post(
        "/api/users",
        json={
            "username": "auditor",
            "email": "auditor@example.com",
            "password": "auditor-password",
            "role": "auditor",
        },
    )
    assert auditor.status_code == 201, auditor.text

    # Anonymous: everything is 401.
    await client.post("/api/auth/logout")
    assert (await client.get("/api/campaigns")).status_code == 401
    assert (await client.get("/api/reviews/queue")).status_code == 401

    # Auditor may read but not write.
    await login(client, "auditor", "auditor-password")
    assert (await client.get("/api/campaigns")).status_code == 200
    assert (await client.get(f"/api/campaigns/{campaign['id']}/export")).status_code == 200
    forbidden = await client.post(f"/api/campaigns/{campaign['id']}/cancel")
    assert forbidden.status_code == 403
    create = await client.post("/api/campaigns", json={"name": "x", "reviewer_identity_id": 1})
    assert create.status_code == 403


async def test_export_csv_shape(admin_client: AsyncClient):
    await seed_two_sources(admin_client)
    campaign = await create_draft(admin_client)
    await admin_client.post(f"/api/campaigns/{campaign['id']}/generate")
    await admin_client.post(f"/api/campaigns/{campaign['id']}/start")
    items = (await admin_client.get(f"/api/campaigns/{campaign['id']}/items")).json()["items"]
    await admin_client.post(
        f"/api/campaigns/{campaign['id']}/items/{items[0]['id']}/decide",
        json={"decision": "revoked", "comment": "No longer needed"},
    )

    export = await admin_client.get(f"/api/campaigns/{campaign['id']}/export")
    assert export.status_code == 200
    assert export.headers["content-type"].startswith("text/csv")
    lines = export.text.strip().splitlines()
    assert lines[0].split(",") == [
        "campaign",
        "identity",
        "source",
        "entitlement",
        "entitlement_type",
        "decision",
        "comment",
        "decided_at",
        "decided_by",
    ]
    assert len(lines) == 4  # header + 3 items
    revoked_rows = [line for line in lines[1:] if ",revoked," in line]
    assert len(revoked_rows) == 1
    assert "No longer needed" in revoked_rows[0]


async def test_dashboard_reflects_campaigns_and_profiles(admin_client: AsyncClient):
    await seed_two_sources(admin_client)
    campaign = await create_draft(admin_client)
    await admin_client.post(f"/api/campaigns/{campaign['id']}/generate")
    await admin_client.post(f"/api/campaigns/{campaign['id']}/start")

    entitlements = (await admin_client.get("/api/entitlements")).json()["items"]
    identities = (await admin_client.get("/api/identities")).json()["items"]
    await admin_client.post(
        "/api/access-profiles",
        json={
            "name": "Baseline",
            "source_id": entitlements[0]["source_id"],
            "entitlement_ids": [entitlements[0]["id"]],
            "identity_ids": [identities[0]["id"]],
        },
    )

    payload = (await admin_client.get("/api/dashboard")).json()
    assert payload["campaign_health"]["active"] == 1
    assert payload["campaign_health"]["items_pending"] == 3
    assert payload["upcoming_campaigns"][0]["id"] == campaign["id"]
    assert payload["top_access_profiles"][0]["name"] == "Baseline"
    # The dashboard card renders these keys directly (frontend TopAccessProfile); a rename on
    # either side shows up as "Source #?" and an empty holder badge in the UI.
    assert set(payload["top_access_profiles"][0]) == {
        "id",
        "name",
        "source",
        "holders",
        "entitlements",
        "is_active",
    }
    assert payload["top_access_profiles"][0]["holders"] == 1
    assert payload["top_access_profiles"][0]["entitlements"] == 1
    assert payload["kpis"]["campaigns_due"]["value"] == 0


async def test_estimate_counts_held_pairs_without_writing(admin_client: AsyncClient):
    await seed_two_sources(admin_client)
    sources = (await admin_client.get("/api/sources")).json()["items"]
    scoped = await admin_client.post(
        "/api/campaigns/estimate",
        json={"scope": {"all_sources": False, "source_ids": [sources[0]["id"]]}},
    )
    assert scoped.status_code == 200, scoped.text
    assert scoped.json() == {"total": 2, "identities": 1, "sources": 1}

    everything = await admin_client.post(
        "/api/campaigns/estimate", json={"scope": {"all_sources": True}}
    )
    assert everything.json()["total"] == 3
    # Estimating must not create a campaign or any items.
    assert (await admin_client.get("/api/campaigns")).json()["total"] == 0
