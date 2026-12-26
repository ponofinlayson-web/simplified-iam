"""Phase O: SCIM / Google Workspace snapshots through the shared sync-apply pipeline."""

from __future__ import annotations

import json
import re
from typing import Any

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import app.services.connectors.google_workspace as google_module
import app.services.connectors.scim as scim_module
from app.models.account import Account, AccountEntitlement
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.models.source import DataSource
from app.models.sync import SyncRun
from app.services.sync_service import SyncError, run_sync

SCIM_BASE = "https://scim.example.com"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"


def scim_user(
    number: int, *, active: bool = True, groups: list[str] | None = None
) -> dict[str, Any]:
    return {
        "id": f"u{number}",
        "userName": f"user{number}",
        "name": {"formatted": f"User {number}"},
        "emails": [{"value": f"user{number}@example.com", "type": "work"}],
        "active": active,
        "groups": [
            {"display": name} for name in (groups if groups is not None else ["Engineering"])
        ],
    }


def scim_transport(
    users: list[dict[str, Any]], groups: list[str] | None = None
) -> httpx.MockTransport:
    group_rows = [
        {"id": name.lower(), "displayName": name} for name in (groups or ["Engineering", "Ops"])
    ]

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/Users":
            return httpx.Response(
                200,
                json={
                    "totalResults": len(users),
                    "itemsPerPage": 100,
                    "startIndex": 1,
                    "Resources": users,
                },
            )
        if request.url.path == "/Groups":
            return httpx.Response(
                200,
                json={
                    "totalResults": len(group_rows),
                    "itemsPerPage": 100,
                    "startIndex": 1,
                    "Resources": group_rows,
                },
            )
        return httpx.Response(404, json={"detail": "nope"})

    return httpx.MockTransport(handle)


def google_user(number: int, **overrides: Any) -> dict[str, Any]:
    record: dict[str, Any] = {
        "id": f"g{number}",
        "primaryEmail": f"guser{number}@example.com",
        "name": {"fullName": f"G User {number}"},
        "suspended": False,
        "isAdmin": False,
    }
    record.update(overrides)
    return record


def google_transport(users: list[dict[str, Any]]) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        if str(request.url) == GOOGLE_TOKEN_URL:
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        path = request.url.path
        if path == "/admin/directory/v1/users":
            return httpx.Response(200, json={"users": users})
        if path == "/admin/directory/v1/groups":
            return httpx.Response(
                200,
                json={"groups": [{"id": "g1", "email": "eng@example.com", "name": "Engineering"}]},
            )
        if path == "/admin/directory/v1/groups/g1/members":
            return httpx.Response(
                200, json={"members": [{"email": "guser1@example.com", "type": "USER"}]}
            )
        if path == "/admin/directory/v1/roles":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "roleId": "superadmin",
                            "roleName": "_SUPER_ADMIN_ROLE_NAME",
                            "isSuperAdminRole": True,
                        }
                    ]
                },
            )
        if path == "/admin/directory/v1/roleAssignments":
            return httpx.Response(
                200, json={"items": [{"roleId": "superadmin", "assignedToUserId": "g1"}]}
            )
        return httpx.Response(404, json={"error": {"message": "nope"}})

    return httpx.MockTransport(handle)


async def make_source(
    db: AsyncSession,
    source_type: str,
    config: dict[str, Any],
    secret: str | None = None,
    **overrides: Any,
) -> DataSource:
    source = DataSource(
        name=f"{source_type} source",
        source_type=source_type,
        connector_config=config,
        connector_secret=secret,
        **overrides,
    )
    db.add(source)
    await db.commit()
    return source


async def rows(db: AsyncSession, model: type) -> list[Any]:
    return list((await db.execute(select(model))).scalars().all())


@pytest.fixture
def google_secret() -> str:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    return json.dumps(
        {
            "type": "service_account",
            "client_email": "a@b.iam.gserviceaccount.com",
            "private_key": pem,
            "token_uri": GOOGLE_TOKEN_URL,
        }
    )


# --------------------------------------------------------------------------------------
# SCIM through run_sync
# --------------------------------------------------------------------------------------


async def test_scim_sync_applies_accounts_entitlements_and_run_stats(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    users = [
        scim_user(1),
        scim_user(2, groups=["Engineering", "Ops"]),
        scim_user(3, active=False, groups=[]),
    ]
    monkeypatch.setattr(scim_module, "TRANSPORT_OVERRIDE", scim_transport(users))
    source = await make_source(
        db, "scim", {"base_url": SCIM_BASE, "auth": {"type": "bearer"}}, "scim-token"
    )

    run = await run_sync(db, source, trigger="manual", actor="admin")
    assert run.status == "success"
    assert run.stats["accounts_seen"] == 3 and run.stats["accounts_created"] == 3
    assert run.stats["entitlements_created"] == 2
    assert run.stats["groups"] == 2 and run.stats["inactive_users"] == 1
    assert run.stats["pages_fetched"] == 2
    accounts = {account.native_id: account for account in await rows(db, Account)}
    assert accounts["u1"].is_active is True and accounts["u3"].is_active is False
    assert accounts["u1"].email == "user1@example.com" and accounts["u1"].display_name == "User 1"
    entitlements = {entitlement.name: entitlement for entitlement in await rows(db, Entitlement)}
    assert set(entitlements) == {"scim:group:Engineering", "scim:group:Ops"}
    assert entitlements["scim:group:Engineering"].display_name == "Engineering"
    assert entitlements["scim:group:Engineering"].entitlement_type == "group"
    assert entitlements["scim:group:Ops"].attributes["member_count"] == 1
    assert all(not entitlement.is_privileged for entitlement in entitlements.values())
    links = await rows(db, AccountEntitlement)
    assert len(links) == 3  # u1 -> Engineering; u2 -> Engineering + Ops
    assert any("Group membership resolved via user_groups" in line for line in run.logs)
    assert any("Collected" in line and "inactive" in line for line in run.logs)
    assert source.last_sync_at is not None


async def test_scim_resync_is_an_upsert_not_a_duplicate(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        scim_module, "TRANSPORT_OVERRIDE", scim_transport([scim_user(1), scim_user(2)])
    )
    source = await make_source(
        db, "scim", {"base_url": SCIM_BASE, "auth": {"type": "bearer"}}, "scim-token"
    )
    await run_sync(db, source, trigger="manual", actor="admin")
    monkeypatch.setattr(
        scim_module,
        "TRANSPORT_OVERRIDE",
        scim_transport(
            [scim_user(1), {**scim_user(2), "name": {"formatted": "Renamed"}}],
            groups=["Engineering"],
        ),
    )
    run = await run_sync(db, source, trigger="manual", actor="admin")
    assert run.status == "success"
    assert run.stats["accounts_seen"] == 2 and run.stats["accounts_updated"] == 2
    assert run.stats["accounts_created"] == 0
    accounts = {account.native_id: account for account in await rows(db, Account)}
    assert len(accounts) == 2 and accounts["u2"].display_name == "Renamed"
    # Catalog entries persist across syncs; membership followed the new user list.
    assert sorted(e.name for e in await rows(db, Entitlement)) == [
        "scim:group:Engineering",
        "scim:group:Ops",
    ]
    assert len(await rows(db, AccountEntitlement)) == 2


async def test_scim_deletion_guard_blocks_a_wiped_directory(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        scim_module,
        "TRANSPORT_OVERRIDE",
        scim_transport([scim_user(number) for number in range(1, 11)]),
    )
    source = await make_source(
        db,
        "scim",
        {"base_url": SCIM_BASE, "auth": {"type": "bearer"}},
        "scim-token",
        delete_guard_percent=50,
    )
    await run_sync(db, source, trigger="manual", actor="admin")
    monkeypatch.setattr(scim_module, "TRANSPORT_OVERRIDE", scim_transport([scim_user(1)]))
    with pytest.raises(SyncError, match="threshold"):
        await run_sync(db, source, trigger="manual", actor="admin")
    assert len(await rows(db, Account)) == 10
    runs = await rows(db, SyncRun)
    assert runs[-1].status == "failed"


async def test_scim_group_members_mode_links_by_member_id(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    users = [scim_user(1, groups=[]), scim_user(2, groups=[])]

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/Users":
            return httpx.Response(200, json={"totalResults": 2, "Resources": users})
        if request.url.path == "/Groups":
            return httpx.Response(
                200,
                json={
                    "totalResults": 1,
                    "Resources": [
                        {"id": "eng", "displayName": "Engineering", "members": [{"value": "u1"}]}
                    ],
                },
            )
        return httpx.Response(404)

    monkeypatch.setattr(scim_module, "TRANSPORT_OVERRIDE", httpx.MockTransport(handle))
    source = await make_source(
        db,
        "scim",
        {"base_url": SCIM_BASE, "auth": {"type": "bearer"}, "group_membership": "group_members"},
        "t",
    )
    run = await run_sync(db, source, trigger="manual", actor="admin")
    assert run.status == "success" and run.stats["groups"] == 1
    accounts = {account.native_id: account for account in await rows(db, Account)}
    engineering = next(e for e in await rows(db, Entitlement) if e.name == "scim:group:Engineering")
    links = {(link.account_id, link.entitlement_id) for link in await rows(db, AccountEntitlement)}
    assert links == {(accounts["u1"].id, engineering.id)}


async def test_scim_sync_failure_leaves_no_partial_state_and_is_audited(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(scim_module, "TRANSPORT_OVERRIDE", scim_transport([scim_user(1)]))
    source = await make_source(
        db, "scim", {"base_url": SCIM_BASE, "auth": {"type": "bearer"}}, "scim-token"
    )
    await run_sync(db, source, trigger="manual", actor="admin")

    def boom(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"detail": "down"})

    monkeypatch.setattr(scim_module, "TRANSPORT_OVERRIDE", httpx.MockTransport(boom))
    with pytest.raises(SyncError, match=re.escape("failed (HTTP 500)")):
        await run_sync(db, source, trigger="manual", actor="admin")
    assert len(await rows(db, Account)) == 1
    runs = await rows(db, SyncRun)
    assert runs[-1].status == "failed"


async def test_scim_connector_error_is_wrapped_as_sync_error(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        scim_module,
        "TRANSPORT_OVERRIDE",
        httpx.MockTransport(lambda request: httpx.Response(401, json={"detail": "no"})),
    )
    source = await make_source(
        db, "scim", {"base_url": SCIM_BASE, "auth": {"type": "bearer"}}, "scim-token"
    )
    with pytest.raises(SyncError, match="authentication failed"):
        await run_sync(db, source, trigger="manual", actor="admin")


# --------------------------------------------------------------------------------------
# Google Workspace through run_sync
# --------------------------------------------------------------------------------------


async def test_google_sync_applies_privilege_and_counters(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch, google_secret: str
) -> None:
    users = [google_user(1, isAdmin=True), google_user(2, suspended=True), google_user(3)]
    monkeypatch.setattr(google_module, "TRANSPORT_OVERRIDE", google_transport(users))
    source = await make_source(
        db,
        "google_workspace",
        {"subject_email": "admin@example.com", "domain": "example.com"},
        google_secret,
    )

    run = await run_sync(db, source, trigger="manual", actor="admin")
    assert run.status == "success"
    assert run.stats["accounts_seen"] == 3 and run.stats["groups"] == 1 and run.stats["roles"] == 1
    assert (
        run.stats["super_admins"] == 1
        and run.stats["suspended"] == 1
        and run.stats["privileged_accounts"] == 1
    )
    accounts = {account.native_id: account for account in await rows(db, Account)}
    assert accounts["g1"].attributes["is_privileged"] is True
    assert accounts["g3"].attributes["is_privileged"] is False
    assert accounts["g2"].is_active is False
    entitlements = {entitlement.name: entitlement for entitlement in await rows(db, Entitlement)}
    assert set(entitlements) == {
        "google:group:eng@example.com",
        "google:role:_SUPER_ADMIN_ROLE_NAME",
    }
    assert entitlements["google:role:_SUPER_ADMIN_ROLE_NAME"].is_privileged is True
    assert entitlements["google:role:_SUPER_ADMIN_ROLE_NAME"].entitlement_type == "role"
    assert entitlements["google:group:eng@example.com"].is_privileged is False


async def test_google_sync_never_lowers_a_manual_privilege_override(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch, google_secret: str
) -> None:
    monkeypatch.setattr(google_module, "TRANSPORT_OVERRIDE", google_transport([google_user(1)]))
    source = await make_source(
        db,
        "google_workspace",
        {"subject_email": "admin@example.com", "domain": "example.com"},
        google_secret,
    )
    await run_sync(db, source, trigger="manual", actor="admin")
    group = next(e for e in await rows(db, Entitlement) if e.name == "google:group:eng@example.com")
    group.is_privileged = True
    await db.commit()
    # The role entitlement is privileged by the connector; the group's manual flag must survive.
    run = await run_sync(db, source, trigger="manual", actor="admin")
    assert run.status == "success"
    entitlements = {entitlement.name: entitlement for entitlement in await rows(db, Entitlement)}
    assert entitlements["google:group:eng@example.com"].is_privileged is True
    assert entitlements["google:role:_SUPER_ADMIN_ROLE_NAME"].is_privileged is True


async def test_google_sync_correlates_accounts_to_identities(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch, google_secret: str
) -> None:
    db.add(Identity(username="guser1", display_name="G User 1", email="guser1@example.com"))
    await db.commit()
    monkeypatch.setattr(google_module, "TRANSPORT_OVERRIDE", google_transport([google_user(1)]))
    source = await make_source(
        db,
        "google_workspace",
        {"subject_email": "admin@example.com", "domain": "example.com"},
        google_secret,
        correlation_config=[{"account_attr": "email", "identity_attr": "email"}],
    )
    run = await run_sync(db, source, trigger="manual", actor="admin")
    assert run.status == "success" and run.stats["accounts_linked"] == 1
    account = (await rows(db, Account))[0]
    assert account.identity_id is not None
