"""Phase N: time-bound access, approver delegation, bulk & scheduled requests."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.access_profile import AccessProfile
from app.models.account import Account
from app.models.delegation import ApprovalDelegation
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.models.mixins import utcnow
from app.models.remediation import RemediationTask
from app.models.requests import AccessRequest
from app.models.source import DataSource
from app.models.user import User
from app.services.delegation import active_delegate
from app.services.time_bound import sweep_time_bound

pytestmark = pytest.mark.asyncio

PASSWORD = "pw-for-tests"

EMPLOYEES = (
    "id,name,email,manager,department,groups\n"
    "1,Alice,alice@example.com,,Engineering,admins\n"
    "2,Bob,bob@example.com,Alice,Sales,devs\n"
    "3,Cara,cara@example.com,Alice,Sales,sales\n"
)


async def _login(
    ac: AsyncClient, username: str = "admin", password: str = "admin-password"
) -> None:
    response = await ac.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text


async def _logout(ac: AsyncClient) -> None:
    response = await ac.post("/api/auth/logout")
    assert response.status_code in (200, 204), response.text


async def _seed_http(client: AsyncClient) -> dict[str, Any]:
    """Authoritative feed with Alice (manager) / Bob / Cara, plus the entitlement ids."""
    await _login(client)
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
    entitlements = (
        await client.get(f"/api/entitlements?source_id={source['id']}&limit=200")
    ).json()
    ents = entitlements["items"] if isinstance(entitlements, dict) else entitlements
    return {
        "source": source,
        "identities": identities,
        "entitlements": {row["name"]: row["id"] for row in ents},
    }


async def _make_user(
    client: AsyncClient, username: str, identity_id: int, role: str = "reviewer"
) -> None:
    response = await client.post(
        "/api/users",
        json={
            "username": username,
            "email": f"{username}@example.com",
            "password": PASSWORD,
            "role": role,
            "identity_id": identity_id,
        },
    )
    assert response.status_code == 201, response.text


async def _make_auditor(client: AsyncClient) -> None:
    response = await client.post(
        "/api/users",
        json={
            "username": "auditor",
            "email": "auditor@example.com",
            "password": PASSWORD,
            "role": "auditor",
        },
    )
    assert response.status_code == 201, response.text


# --------------------------------------------------------------------------------------------
# Service-level sweep helpers
# -------------------------------------------------------------------------------------------


async def _sweep_identity(
    db: AsyncSession, username: str, manager_id: int | None = None
) -> Identity:
    row = Identity(
        username=username,
        email=f"{username}@example.com",
        display_name=username.capitalize(),
        manager_identity_id=manager_id,
        lifecycle_state="active",
        is_active=True,
    )
    db.add(row)
    await db.flush()
    return row


async def _seed_sweep(db: AsyncSession) -> dict[str, Any]:
    admin = await db.scalar(select(User).where(User.username == "admin"))
    assert admin is not None
    alice = await _sweep_identity(db, "alice")
    source = DataSource(name="source", source_type="delimited_file", is_authoritative=True)
    db.add(source)
    await db.flush()
    ent = Entitlement(source_id=source.id, name="devs", entitlement_type="group")
    db.add(ent)
    await db.flush()
    profile = AccessProfile(
        name="Developers", source_id=source.id, requestable=True, is_active=True, entitlements=[ent]
    )
    db.add(profile)
    await db.flush()
    db.add(
        Account(
            source_id=source.id,
            native_id="alice",
            account_name="alice",
            identity_id=alice.id,
            is_orphan=False,
            entitlements=[ent],
        )
    )
    await db.flush()
    return {
        "admin": admin,
        "identity": alice,
        "source": source,
        "profile": profile,
        "entitlement": ent,
    }


async def _request(
    db: AsyncSession,
    seeded: dict[str, Any],
    *,
    status: str,
    starts_at=None,
    expires_at=None,
) -> AccessRequest:
    row = AccessRequest(
        identity_id=seeded["identity"].id,
        requested_by_user_id=seeded["admin"].id,
        access_profile_id=seeded["profile"].id,
        source_id=seeded["source"].id,
        status=status,
        starts_at=starts_at,
        expires_at=expires_at,
    )
    db.add(row)
    await db.flush()
    return row


# --------------------------------------------------------------------------------------------
# 1. Window validation + scheduled/expired lifecycle + sweep fire-once
# -------------------------------------------------------------------------------------------


async def test_window_validation_rejects_backwards_and_past_expiry() -> None:
    from app.services.requests.common import RequestError
    from app.services.requests.submit import _validate_window

    now = utcnow()
    with pytest.raises(RequestError) as caught:
        _validate_window(now + timedelta(hours=2), now + timedelta(hours=1))
    assert "Expiry must be after the start time" in str(caught.value)

    with pytest.raises(RequestError) as caught:
        _validate_window(None, now - timedelta(hours=1))
    assert "Expiry must be in the future" in str(caught.value)

    # Valid windows do not raise.
    _validate_window(now + timedelta(hours=1), now + timedelta(hours=2))
    _validate_window(now + timedelta(hours=1), None)


async def test_sweep_grants_scheduled_once_and_revokes_fulfilled_once(
    seeded_db: AsyncSession,
) -> None:
    seeded = await _seed_sweep(seeded_db)
    now = utcnow()
    scheduled = await _request(
        seeded_db, seeded, status="scheduled", starts_at=now - timedelta(minutes=1)
    )
    fulfilled = await _request(
        seeded_db, seeded, status="fulfilled", expires_at=now - timedelta(minutes=1)
    )
    await seeded_db.commit()

    first = await sweep_time_bound(seeded_db)
    await seeded_db.commit()

    assert first == {"granted": 1, "revoked": 1, "errors": 0}, first

    await seeded_db.refresh(scheduled)
    await seeded_db.refresh(fulfilled)
    assert scheduled.status == "approved"
    assert scheduled.fulfilment_task_id is not None
    assert fulfilled.status == "expired"

    grant_task = await seeded_db.get(RemediationTask, scheduled.fulfilment_task_id)
    assert grant_task is not None and grant_task.kind == "grant"

    remove_tasks = (
        (
            await seeded_db.execute(
                select(RemediationTask).where(
                    RemediationTask.kind == "remove",
                    RemediationTask.identity_id == seeded["identity"].id,
                    RemediationTask.entitlement_id == seeded["entitlement"].id,
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(remove_tasks) == 1

    second = await sweep_time_bound(seeded_db)
    await seeded_db.commit()
    assert second == {"granted": 0, "revoked": 0, "errors": 0}, second


async def test_sweep_does_not_grant_a_future_scheduled_request(seeded_db: AsyncSession) -> None:
    seeded = await _seed_sweep(seeded_db)
    now = utcnow()
    future = await _request(
        seeded_db, seeded, status="scheduled", starts_at=now + timedelta(hours=1)
    )
    await seeded_db.commit()

    result = await sweep_time_bound(seeded_db)
    await seeded_db.commit()
    assert result == {"granted": 0, "revoked": 0, "errors": 0}, result
    await seeded_db.refresh(future)
    assert future.status == "scheduled"
    assert future.fulfilment_task_id is None


# --------------------------------------------------------------------------------------------
# 2. Delegation: resolve, substitute, supersede, cancel, RBAC, audit
# -------------------------------------------------------------------------------------------


async def test_delegation_resolves_an_active_in_window_delegate(seeded_db: AsyncSession) -> None:
    alice = await _sweep_identity(seeded_db, "alice")
    bob = await _sweep_identity(seeded_db, "bob")
    now = utcnow()
    assert await active_delegate(seeded_db, alice.id) is None

    delegation = ApprovalDelegation(
        delegator_identity_id=alice.id,
        delegate_identity_id=bob.id,
        starts_at=now - timedelta(hours=1),
        ends_at=now + timedelta(hours=1),
        reason="on vacation",
        status="active",
        created_by="admin",
    )
    seeded_db.add(delegation)
    await seeded_db.commit()

    resolved = await active_delegate(seeded_db, alice.id)
    assert resolved is not None and resolved[1].id == bob.id

    # Out of window (future) → no delegate.
    delegation.starts_at = now + timedelta(hours=2)
    delegation.ends_at = now + timedelta(hours=3)
    await seeded_db.commit()
    assert await active_delegate(seeded_db, alice.id) is None


async def test_delegation_substitutes_assignee_and_persists_delegator(client: AsyncClient) -> None:
    seeded = await _seed_http(client)
    identities = seeded["identities"]
    alice, bob, cara = identities["Alice"], identities["Bob"], identities["Cara"]
    await _make_user(client, "alice", alice["id"])
    await _make_user(client, "bob", bob["id"])
    await _make_user(client, "cara", cara["id"])

    devs = seeded["entitlements"]["sales"]
    profile = await client.post(
        "/api/access-profiles",
        json={
            "name": "Sales team",
            "source_id": seeded["source"]["id"],
            "entitlement_ids": [devs],
            "requestable": True,
            "approval_route": ["manager"],
        },
    )
    assert profile.status_code == 201, profile.text
    profile_id = profile.json()["id"]

    # Alice (Bob's manager) delegates to Cara; the admin records it on her behalf.
    now = utcnow()
    delegation = await client.post(
        "/api/delegations",
        json={
            "delegator_identity_id": alice["id"],
            "delegate_identity_id": cara["id"],
            "starts_at": (now - timedelta(hours=1)).isoformat(),
            "ends_at": (now + timedelta(days=1)).isoformat(),
            "reason": "on vacation",
        },
    )
    assert delegation.status_code == 201, delegation.text

    await _logout(client)
    await _login(client, "bob", PASSWORD)
    submitted = await client.post(
        "/api/requests",
        json={
            "access_profile_id": profile_id,
            "identity_id": bob["id"],
            "justification": "need it",
        },
    )
    assert submitted.status_code == 201, submitted.text
    detail = (await client.get(f"/api/requests/{submitted.json()['id']}")).json()
    manager_row = next(a for a in detail["approvals"] if a["role"] == "manager")
    assert manager_row["assignee_identity_id"] == cara["id"]
    assert manager_row["delegated_from_identity_id"] == alice["id"]
    assert manager_row["delegated_from_name"] == "Alice"


async def test_delegation_supersede_cancel_and_audit(client: AsyncClient) -> None:
    seeded = await _seed_http(client)
    identities = seeded["identities"]
    alice, bob = identities["Alice"], identities["Bob"]
    now = utcnow()

    first = await client.post(
        "/api/delegations",
        json={
            "delegator_identity_id": alice["id"],
            "delegate_identity_id": bob["id"],
            "starts_at": (now - timedelta(hours=1)).isoformat(),
            "ends_at": (now + timedelta(days=1)).isoformat(),
            "reason": "first",
        },
    )
    assert first.status_code == 201, first.text
    first_id = first.json()["id"]

    second = await client.post(
        "/api/delegations",
        json={
            "delegator_identity_id": alice["id"],
            "delegate_identity_id": bob["id"],
            "starts_at": now.isoformat(),
            "ends_at": (now + timedelta(days=2)).isoformat(),
            "reason": "second",
        },
    )
    assert second.status_code == 201, second.text
    second_id = second.json()["id"]

    listing = (await client.get("/api/delegations?limit=200")).json()["items"]
    first_row = next(row for row in listing if row["id"] == first_id)
    assert first_row["status"] == "ended"

    cancelled = await client.delete(f"/api/delegations/{second_id}")
    assert cancelled.status_code == 200, cancelled.text
    listing = (await client.get("/api/delegations?limit=200")).json()["items"]
    second_row = next(row for row in listing if row["id"] == second_id)
    assert second_row["status"] == "cancelled"

    audit = (await client.get("/api/audit?limit=500")).json()
    actions = {row["action"] for row in audit["items"]}
    assert "delegation.create" in actions
    assert "delegation.cancel" in actions
    assert "delegation.superseded" in actions


async def test_delegation_rbac_auditor_read_only(client: AsyncClient) -> None:
    seeded = await _seed_http(client)
    identities = seeded["identities"]
    alice, bob = identities["Alice"], identities["Bob"]
    now = utcnow()
    await _make_auditor(client)

    # An auditor may read…
    await _logout(client)
    await _login(client, "auditor", PASSWORD)
    assert (await client.get("/api/delegations?limit=200")).status_code == 200

    # …but not write a delegation for someone else.
    forbidden = await client.post(
        "/api/delegations",
        json={
            "delegator_identity_id": alice["id"],
            "delegate_identity_id": bob["id"],
            "starts_at": now.isoformat(),
            "ends_at": (now + timedelta(days=1)).isoformat(),
            "reason": "vacation",
        },
    )
    assert forbidden.status_code == 403, forbidden.text


# --------------------------------------------------------------------------------------------
# 3. Bulk requests: per-item savepoint + results
# -------------------------------------------------------------------------------------------


async def test_bulk_requests_partial_success_keeps_valid_items(client: AsyncClient) -> None:
    seeded = await _seed_http(client)
    ids = seeded["entitlements"]
    alice = seeded["identities"]["Alice"]
    devs = await client.post(
        "/api/access-profiles",
        json={
            "name": "Devs",
            "source_id": seeded["source"]["id"],
            "entitlement_ids": [ids["devs"]],
            "requestable": True,
        },
    )
    sales = await client.post(
        "/api/access-profiles",
        json={
            "name": "Sales",
            "source_id": seeded["source"]["id"],
            "entitlement_ids": [ids["sales"]],
            "requestable": True,
        },
    )
    assert devs.status_code == 201 and sales.status_code == 201
    await _make_user(client, "alice", alice["id"])
    await _logout(client)
    await _login(client, "alice", PASSWORD)

    now = utcnow()
    response = await client.post(
        "/api/requests/bulk",
        json={
            "items": [
                {"access_profile_id": devs.json()["id"], "justification": "first"},
                {
                    "access_profile_id": sales.json()["id"],
                    "starts_at": (now + timedelta(hours=2)).isoformat(),
                    "expires_at": (now + timedelta(hours=1)).isoformat(),
                },
                {"access_profile_id": sales.json()["id"], "justification": "third"},
            ]
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert len(body["created"]) == 2, body
    assert [row["access_profile_id"] for row in body["created"]] == [
        devs.json()["id"],
        sales.json()["id"],
    ]
    assert len(body["failed"]) == 1, body
    assert body["failed"][0]["index"] == 1
    assert "Expiry" in body["failed"][0]["detail"]


# --------------------------------------------------------------------------------------------
# 4. Stats counters
# -------------------------------------------------------------------------------------------


async def test_stats_count_scheduled(client: AsyncClient) -> None:
    seeded = await _seed_http(client)
    identities = seeded["identities"]
    alice = identities["Alice"]
    ids = seeded["entitlements"]
    profile = await client.post(
        "/api/access-profiles",
        json={
            "name": "Developers",
            "source_id": seeded["source"]["id"],
            "entitlement_ids": [ids["devs"]],
            "requestable": True,
            "approval_route": ["administrator"],
        },
    )
    assert profile.status_code == 201, profile.text
    profile_id = profile.json()["id"]
    await _make_user(client, "alice", alice["id"])
    await _logout(client)
    await _login(client, "alice", PASSWORD)

    now = utcnow()
    submitted = await client.post(
        "/api/requests",
        json={
            "access_profile_id": profile_id,
            "justification": "future",
            "starts_at": (now + timedelta(hours=1)).isoformat(),
        },
    )
    assert submitted.status_code == 201, submitted.text
    request_id = submitted.json()["id"]
    detail = (await client.get(f"/api/requests/{request_id}")).json()
    admin_row = next(a for a in detail["approvals"] if a["role"] == "administrator")
    await _logout(client)
    await _login(client)  # admin decides
    decided = await client.post(
        f"/api/requests/{request_id}/decide",
        json={"approval_id": admin_row["id"], "decision": "approved"},
    )
    assert decided.status_code == 200, decided.text
    assert (await client.get(f"/api/requests/{request_id}")).json()["status"] == "scheduled"

    stats = (await client.get("/api/requests/stats")).json()
    assert stats["scheduled"] == 1, stats
    assert stats["expiring_30d"] == 0, stats
