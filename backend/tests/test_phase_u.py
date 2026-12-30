"""Phase U tests: global search scoping/grouping, saved views, bulk actions, user prefs."""

from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password
from app.models.access_profile import AccessProfile
from app.models.account import Account
from app.models.campaign import Campaign
from app.models.catalog import CatalogRole, CatalogVendor
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.models.requests import AccessRequest
from app.models.source import DataSource
from app.models.user import User

pytestmark = pytest.mark.asyncio

SEARCH_GROUPS = {
    "identities",
    "accounts",
    "entitlements",
    "sources",
    "access_profiles",
    "campaigns",
    "catalog_roles",
    "requests",
}


async def _seed_search_data(db: AsyncSession) -> None:
    """One row per group plus identities with a manager for reviewer scoping."""
    reviewer = Identity(
        username="reviewer", email="reviewer@example.com", display_name="Reviewer Person"
    )
    alice = Identity(username="alice", email="alice@example.com", display_name="Alice Example")
    bob = Identity(username="bob", email="bob@example.com", display_name="Bob Example")
    carol = Identity(username="carol", email="carol@example.com", display_name="Carol Example")
    db.add_all([reviewer, alice, bob, carol])
    await db.flush()
    alice.manager_identity_id = reviewer.id
    carol.manager_identity_id = reviewer.id

    source = DataSource(name="Payroll", description="HR payroll feed", source_type="delimited_file")
    db.add(source)
    await db.flush()

    db.add_all(
        [
            Account(
                source_id=source.id,
                native_id="alice-acct",
                account_name="Alice Account",
                email="alice@example.com",
            ),
            Entitlement(source_id=source.id, name="Engineers", display_name="Engineering Access"),
            AccessProfile(
                name="Engineering Access", description="Engineering bundle", source_id=source.id
            ),
            Campaign(name="Q4 Certification"),
        ]
    )
    db.add(
        CatalogVendor(
            code="TESTV",
            vendor="Test Vendor",
            product="Test Product",
            docs_url="https://example.com",
            description_license="proprietary",
            reviewed_at="2026-01-01",
        )
    )
    await db.flush()
    db.add(
        CatalogRole(
            vendor_code="TESTV",
            key="test-admin",
            origin="native",
            name="Test Admin",
            description="A test role",
        )
    )
    admin_user = await db.scalar(select(User).where(User.username == "admin"))
    profile = await db.scalar(
        select(AccessProfile).where(AccessProfile.name == "Engineering Access")
    )
    db.add(
        AccessRequest(
            identity_id=alice.id,
            requested_by_user_id=admin_user.id,
            access_profile_id=profile.id,
            source_id=source.id,
        )
    )
    await db.commit()


async def test_search_grouping_and_admin_scope(
    admin_client: AsyncClient, seeded_db: AsyncSession
) -> None:
    await _seed_search_data(seeded_db)
    response = await admin_client.get("/api/search", params={"q": "a", "limit": 10})
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body.keys()) == SEARCH_GROUPS
    # "a" matches alice/account names/"Payroll"/campaign "Q4"/catalog "Test"/"Engineering"/request.
    assert body["identities"], body
    assert body["accounts"], body
    assert body["sources"], body
    assert body["access_profiles"], body
    assert body["campaigns"], body
    assert body["catalog_roles"], body
    assert body["requests"], body
    # Each item carries the render contract: type + label + href.
    first = body["identities"][0]
    assert first["type"] == "identity"
    assert first["label"]
    assert first["href"].startswith("/identities/")


async def test_search_reviewer_is_scoped(client: AsyncClient, seeded_db: AsyncSession) -> None:
    await _seed_search_data(seeded_db)
    seeded_db.add(
        User(
            username="reviewer",
            email="reviewer@example.com",
            password_hash=hash_password("reviewer-password"),
            role="reviewer",
        )
    )
    await seeded_db.commit()
    from tests.conftest import login

    await login(client, "reviewer", "reviewer-password")
    response = await client.get("/api/search", params={"q": "a", "limit": 10})
    assert response.status_code == 200, response.text
    body = response.json()
    # Admin-only groups must be empty for a reviewer (no leak beyond the list pages).
    assert body["accounts"] == []
    assert body["entitlements"] == []
    assert body["sources"] == []
    assert body["catalog_roles"] == []
    # Identities are scoped to self + reports: alice/carol/reviewer visible, bob is not.
    labels = {item["label"] for item in body["identities"]}
    assert "bob" not in {item["label"] for item in body["identities"]}
    assert labels  # reviewer sees at least themselves


async def test_saved_view_crud_and_ownership(client: AsyncClient, seeded_db: AsyncSession) -> None:
    from tests.conftest import login

    await login(client, "admin", "admin-password")
    created = await client.post(
        "/api/saved-views",
        json={
            "page": "identities",
            "name": "Active engineers",
            "filters": {"status": "active"},
            "columns": ["name", "email"],
        },
    )
    assert created.status_code == 201, created.text
    view = created.json()
    assert view["id"]
    assert view["page"] == "identities"

    listing = (await client.get("/api/saved-views?page=identities")).json()
    assert any(row["id"] == view["id"] for row in listing)

    renamed = await client.put(
        f"/api/saved-views/{view['id']}", json={"name": "Engineers", "is_default": True}
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "Engineers"
    assert renamed.json()["is_default"] is True

    # A different non-admin user cannot touch the admin's view.
    seeded_db.add(
        User(
            username="other",
            email="other@example.com",
            password_hash=hash_password("other-password"),
            role="auditor",
        )
    )
    await seeded_db.commit()
    await login(client, "other", "other-password")
    forbidden = await client.put(f"/api/saved-views/{view['id']}", json={"name": "Nope"})
    assert forbidden.status_code == 403, forbidden.text
    deleted = await client.delete(f"/api/saved-views/{view['id']}")
    assert deleted.status_code == 403, deleted.text

    # The owner can delete it.
    await login(client, "admin", "admin-password")
    removed = await client.delete(f"/api/saved-views/{view['id']}")
    assert removed.status_code == 204, removed.text
    remaining = (await client.get("/api/saved-views?page=identities")).json()
    assert all(row["id"] != view["id"] for row in remaining)


async def test_bulk_state_per_item_results_and_audit(
    admin_client: AsyncClient, seeded_db: AsyncSession
) -> None:
    seeded_db.add_all(
        [
            Identity(username="bulk-a", email="bulk-a@example.com"),
            Identity(username="bulk-b", email="bulk-b@example.com"),
        ]
    )
    await seeded_db.commit()
    ids = [
        i.id
        for i in (
            await seeded_db.execute(
                select(Identity).where(Identity.username.in_(["bulk-a", "bulk-b"]))
            )
        ).scalars()
    ]
    ids.append(999999)  # a missing id that must land in `failed`

    response = await admin_client.patch(
        "/api/identities/bulk-state", json={"ids": ids, "active": False}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body.keys()) == {"done", "failed"}
    assert len(body["done"]) == 2, body
    assert [item["id"] for item in body["failed"]] == [999999]

    audit = (await admin_client.get("/api/audit?limit=500")).json()
    assert any(row["action"] == "identity.bulk_state" for row in audit["items"])


async def test_timezone_language_persistence_and_ui_settings(admin_client: AsyncClient) -> None:
    me = await admin_client.patch(
        "/api/auth/me", json={"timezone": "Europe/Paris", "language": "fr"}
    )
    assert me.status_code == 200, me.text
    assert me.json()["timezone"] == "Europe/Paris"
    assert me.json()["language"] == "fr"

    # Explicit null clears back to the instance default.
    cleared = await admin_client.patch("/api/auth/me", json={"timezone": None})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["timezone"] is None

    settings = await admin_client.get("/api/ui-settings")
    assert settings.status_code == 200, settings.text
    assert settings.json()["default_timezone"] == "UTC"
    assert settings.json()["default_language"] == "en"

    updated = await admin_client.put(
        "/api/ui-settings", json={"default_timezone": "America/New_York", "default_language": "en"}
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["default_timezone"] == "America/New_York"
