"""Phase F2: per-vendor enablement and custom roles through the API.

Covers the brief's §1 and §3 tests: admin-only toggle, counts before/after, disabled vendors
excluded from lists and suggestions, auto-link on enable, dormant privileged inheritance,
persistence across reloads, unknown code 404, audit entries, first-boot seeding from
``enabled_by_default``, custom-role create/edit/delete with the native attributes, loader safety.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.db as db_module
from app.core.security import hash_password
from app.db import get_db
from app.main import app
from app.models.audit import AuditEntry
from app.models.catalog import CatalogRole, CatalogVendor, EntitlementCatalogLink
from app.models.entitlement import Entitlement
from app.models.source import DataSource
from app.models.user import User

PHASE_F_VENDORS = ("github", "google-workspace", "microsoft-entra-id", "okta", "slack")
F2_VENDORS = ("atlassian", "gitlab", "datadog", "zendesk", "aws")
SAAS_VENDORS = (
    "salesforce",
    "servicenow",
    "snowflake",
    "mongodb-atlas",
    "confluent-cloud",
    "databricks",
    "cloudflare",
    "hubspot",
    "zoom",
    "workday",
)


@pytest_asyncio.fixture
async def f2_app(engine):
    """App bound to the test DB with an admin and a reviewer."""
    original_factory = db_module.SessionLocal
    db_module.SessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async def _override():
        async with db_module.SessionLocal() as session:
            yield session

    app.dependency_overrides.clear()
    app.dependency_overrides[get_db] = _override
    async with db_module.SessionLocal() as session:
        session.add_all(
            [
                User(
                    username="admin",
                    email="admin@example.com",
                    password_hash=hash_password("admin-password"),
                    role="admin",
                    is_active=True,
                ),
                User(
                    username="reviewer",
                    email="reviewer@example.com",
                    password_hash=hash_password("reviewer-password"),
                    role="reviewer",
                ),
            ]
        )
        await session.commit()
    yield
    app.dependency_overrides.clear()
    db_module.SessionLocal = original_factory


def _client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver")


async def _login(ac: AsyncClient, username: str, password: str) -> None:
    response = await ac.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text


@pytest_asyncio.fixture
async def admin(f2_app) -> AsyncIterator[AsyncClient]:
    async with _client() as ac:
        await _login(ac, "admin", "admin-password")
        yield ac


@pytest_asyncio.fixture
async def reviewer(f2_app) -> AsyncIterator[AsyncClient]:
    async with _client() as ac:
        await _login(ac, "reviewer", "reviewer-password")
        yield ac


async def _vendors(ac: AsyncClient) -> dict[str, dict]:
    response = await ac.get("/api/catalog/vendors")
    assert response.status_code == 200, response.text
    return {item["code"]: item for item in response.json()["items"]}


async def _role_ids(db: AsyncSession, vendor_code: str) -> list[int]:
    rows = (
        (await db.execute(select(CatalogRole.id).where(CatalogRole.vendor_code == vendor_code)))
        .scalars()
        .all()
    )
    return list(rows)


async def _audit(db: AsyncSession, action: str) -> list[AuditEntry]:
    rows = (await db.execute(select(AuditEntry).where(AuditEntry.action == action))).scalars().all()
    return list(rows)


# ---------------------------------------------------------------------------------------------
# Enablement
# ---------------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_first_boot_seeds_five_enabled_and_nine_available(admin) -> None:
    vendors = await _vendors(admin)
    assert len(vendors) == 24
    enabled = {code for code, item in vendors.items() if item["enabled"]}
    assert enabled == set(PHASE_F_VENDORS)
    meta = (await admin.get("/api/catalog/meta")).json()
    assert meta["role_count"] == 215
    listed = (await admin.get("/api/catalog/roles", params={"limit": 1})).json()["total"]
    assert listed == 215
    for code in (
        *F2_VENDORS,
        "oracle-oic",
        "oracle-epm",
        "oracle-oci",
        "oracle-fusion",
        *SAAS_VENDORS,
    ):
        assert vendors[code]["role_count"] >= 3, code


@pytest.mark.asyncio
async def test_disabled_vendors_are_absent_from_every_list_and_suggestions(admin, db) -> None:
    """A disabled vendor is dormant: its roles are not listed, not suggested, not linkable."""
    await _vendors(admin)
    for code in F2_VENDORS:
        listed = (await admin.get("/api/catalog/roles", params={"vendor": code})).json()
        assert listed["total"] == 0, code
    search = (await admin.get("/api/catalog/roles", params={"q": "Site admin"})).json()
    assert all(item["vendor_code"] != "atlassian" for item in search["items"])

    source = DataSource(name="atl-src", source_type="web_api", connector_config={})
    db.add(source)
    await db.flush()
    entitlement = Entitlement(
        source_id=source.id,
        name="Site admin",
        display_name="Site admin",
        entitlement_type="role",
        attributes={"catalog_key": "atlassian/site-admin"},
    )
    db.add(entitlement)
    await db.commit()
    # Suggestions never propose a dormant role; a manual link to one is refused (400).
    suggestions = (
        await admin.get("/api/catalog/suggest", params={"entitlement_id": entitlement.id})
    ).json()
    assert all(item["vendor_code"] != "atlassian" for item in suggestions)
    dormant_id = (await _role_ids(db, "atlassian"))[0]
    refused = await admin.post(
        "/api/catalog/links",
        json={"entitlement_id": entitlement.id, "catalog_role_id": dormant_id},
    )
    assert refused.status_code == 400, refused.text
    assert (
        "disabled" in refused.json()["detail"].lower()
        or "retired" in refused.json()["detail"].lower()
    )


@pytest.mark.asyncio
async def test_toggle_is_admin_only_and_audits(admin, reviewer) -> None:
    denied = await reviewer.patch("/api/catalog/vendors/atlassian", json={"enabled": True})
    assert denied.status_code == 403
    unknown = await admin.patch("/api/catalog/vendors/nope", json={"enabled": True})
    assert unknown.status_code == 404 and unknown.json()["detail"] == "Vendor not found"
    # Idempotent: toggling to the current state is a no-op with changed=false.
    same = await admin.patch("/api/catalog/vendors/slack", json={"enabled": True})
    assert same.status_code == 200 and same.json()["result"] == {"changed": False}


@pytest.mark.asyncio
async def test_enable_imports_roles_auto_links_and_audits(admin, db) -> None:
    source = DataSource(name="atl-src", source_type="web_api", connector_config={})
    db.add(source)
    await db.flush()
    entitlement = Entitlement(
        source_id=source.id,
        name="Site admin",
        display_name="Site admin",
        entitlement_type="role",
        attributes={"catalog_key": "atlassian/site-admin"},
    )
    db.add(entitlement)
    await db.commit()
    before = await _vendors(admin)
    assert before["atlassian"]["enabled"] is False
    await db.refresh(entitlement)
    assert entitlement.is_privileged is False

    response = await admin.patch("/api/catalog/vendors/atlassian", json={"enabled": True})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["vendor"]["enabled"] is True
    assert body["result"]["changed"] is True
    assert body["result"]["roles"] == before["atlassian"]["role_count"] == 6
    assert body["result"]["privileged"] == 5
    assert body["result"]["links_created"] == 1

    after = await _vendors(admin)
    assert after["atlassian"]["enabled"] is True
    meta = (await admin.get("/api/catalog/meta")).json()
    assert meta["role_count"] == 215 + 6
    listed = (await admin.get("/api/catalog/roles", params={"vendor": "atlassian"})).json()
    assert listed["total"] == 6
    link = await db.get(EntitlementCatalogLink, entitlement.id)
    assert link is not None and link.catalog_role_id is not None
    await db.refresh(entitlement)
    assert entitlement.is_privileged is True

    entries = await _audit(db, "catalog.vendor_enabled")
    assert len(entries) == 1 and entries[0].entity_id == "atlassian"
    assert entries[0].details["links_created"] == 1


@pytest.mark.asyncio
async def test_disable_makes_vendor_dormant_and_reenable_restores(admin, db) -> None:
    await _vendors(admin)
    source = DataSource(name="slack-src", source_type="web_api", connector_config={})
    db.add(source)
    await db.flush()
    entitlement = Entitlement(
        source_id=source.id,
        name="Workspace Admin",
        display_name="Workspace Admin",
        entitlement_type="role",
        attributes={"catalog_key": "slack/workspace-admin"},
    )
    db.add(entitlement)
    await db.commit()
    applied = await admin.post(
        "/api/catalog/auto-link", json={"source_id": source.id, "dry_run": False}
    )
    assert applied.status_code == 200 and applied.json()["linked"] == 1, applied.text
    await db.refresh(entitlement)
    assert entitlement.is_privileged is True

    response = await admin.patch("/api/catalog/vendors/slack", json={"enabled": False})
    assert response.status_code == 200, response.text
    assert response.json()["result"]["dormant_links"] == 1
    listed = (await admin.get("/api/catalog/roles", params={"vendor": "slack"})).json()
    assert listed["total"] == 0
    await db.refresh(entitlement)
    assert entitlement.is_privileged is True  # the stored flag is kept for when it returns
    item = (await admin.get("/api/entitlements", params={"source_id": source.id})).json()["items"][
        0
    ]
    assert item["is_privileged"] is True and item["effective_privileged"] is False
    assert item["catalog"] is None and item["privileged_source"] == "entitlement"
    stats = (await admin.get("/api/entitlements/stats")).json()
    assert stats["privileged"] == 0
    dashboard = (await admin.get("/api/dashboard")).json()
    assert dashboard["kpis"]["privileged"]["value"] == 0

    # Nothing is lost: the link row survives; enabling again brings everything back.
    link = await db.get(EntitlementCatalogLink, entitlement.id)
    assert link is not None and link.dismissed is False
    back = await admin.patch("/api/catalog/vendors/slack", json={"enabled": True})
    assert back.status_code == 200 and back.json()["result"]["changed"] is True
    restored = (await admin.get("/api/entitlements", params={"source_id": source.id})).json()[
        "items"
    ][0]
    assert restored["effective_privileged"] is True and restored["catalog"] is not None
    assert (await admin.get("/api/dashboard")).json()["kpis"]["privileged"]["value"] == 1
    disabled_audit, enabled_audit = (
        await _audit(db, "catalog.vendor_disabled"),
        await _audit(db, "catalog.vendor_enabled"),
    )
    assert len(disabled_audit) == 1 and disabled_audit[0].details["dormant_links"] == 1
    assert len(enabled_audit) == 1


async def _count_by_origin(db: AsyncSession) -> dict[str, int]:
    rows = (
        await db.execute(select(CatalogRole.origin, func.count()).group_by(CatalogRole.origin))
    ).all()
    return {str(origin): int(count) for origin, count in rows}


@pytest.mark.asyncio
async def test_loader_never_touches_custom_roles_and_enablement_persists(admin, db) -> None:
    """Reload keeps custom roles and the enabled flags; custom rows are never retired."""
    await _vendors(admin)
    await admin.patch("/api/catalog/vendors/gitlab", json={"enabled": True})
    await admin.post(
        "/api/catalog/vendors/gitlab/roles",
        json={
            "name": "Release Manager",
            "description": "Runs the release pipeline.",
            "privileged": True,
            "privileged_detail": "Can deploy to production.",
        },
    )
    before = await _count_by_origin(db)
    assert before["custom"] == 1
    reload_response = await admin.post("/api/catalog/reload")
    assert reload_response.status_code == 200, reload_response.text
    assert reload_response.json()["retired"] == 0
    after = await _count_by_origin(db)
    assert after == before
    enabled = {
        code: (await db.get(CatalogVendor, code)).enabled
        for code in (*PHASE_F_VENDORS, *F2_VENDORS)
    }
    assert enabled["gitlab"] is True and enabled["atlassian"] is False


# ---------------------------------------------------------------------------------------------
# Custom roles
# ---------------------------------------------------------------------------------------------


def _custom_payload(**overrides) -> dict:
    payload = {
        "name": "Release Manager",
        "description": "Runs the release pipeline and approves production deploys.",
        "summary": "Owns the release pipeline.",
        "category": "Other",
        "tier": "admin",
        "privileged": True,
        "privileged_detail": "Can deploy to production.",
        "is_default": False,
        "source_url": "https://example.test/docs/release-manager",
        "attributes": {"scope": "group"},
    }
    payload.update(overrides)
    return payload


@pytest.mark.asyncio
async def test_custom_role_lifecycle_with_native_attributes(admin, db) -> None:
    await admin.patch("/api/catalog/vendors/gitlab", json={"enabled": True})
    created = await admin.post("/api/catalog/vendors/gitlab/roles", json=_custom_payload())
    assert created.status_code == 201, created.text
    role = created.json()
    assert role["origin"] == "custom" and role["vendor_code"] == "gitlab"
    assert role["key"] == "release-manager"  # slug from the name
    assert role["privileged"] is True and role["privileged_basis"] == "custom"
    assert role["privileged_detail"] == "Can deploy to production."
    assert role["category"] == "Other" and role["tier"] == "admin"
    assert role["attributes"] == {"scope": "group"}
    assert role["source_url"] == "https://example.test/docs/release-manager"
    assert role["created_by"] == "admin"

    # It lists with the vendor's native roles and is filterable by origin.
    listed = (
        await admin.get("/api/catalog/roles", params={"vendor": "gitlab", "origin": "custom"})
    ).json()
    assert [item["id"] for item in listed["items"]] == [role["id"]]
    assert listed["items"][0]["origin"] == "custom"
    detail = (await admin.get(f"/api/catalog/roles/{role['id']}")).json()
    assert detail["origin"] == "custom" and detail["key"] == "release-manager"

    # Edit: rename, change key, turn privileged off (reason becomes optional).
    updated = await admin.put(
        f"/api/catalog/roles/{role['id']}",
        json=_custom_payload(
            key="release-captain",
            name="Release Captain",
            privileged=False,
            tier="member",
            attributes={"scope": "project"},
        ),
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["key"] == "release-captain"
    assert updated.json()["privileged"] is False and updated.json()["privileged_detail"] is None
    assert updated.json()["tier"] == "member"

    # Native roles stay read-only.
    native_id = next(
        item["id"]
        for item in (
            await admin.get("/api/catalog/roles", params={"vendor": "gitlab", "origin": "native"})
        ).json()["items"]
    )
    assert (
        await admin.put(f"/api/catalog/roles/{native_id}", json=_custom_payload())
    ).status_code == 403
    assert (await admin.delete(f"/api/catalog/roles/{native_id}")).status_code == 403

    # Delete cascades the links and reports how many.
    source = DataSource(name="gl-src", source_type="web_api", connector_config={})
    db.add(source)
    await db.flush()
    entitlement = Entitlement(
        source_id=source.id,
        name="Release Captain",
        display_name="Release Captain",
        entitlement_type="role",
    )
    db.add(entitlement)
    await db.commit()
    linked = await admin.post(
        "/api/catalog/links", json={"entitlement_id": entitlement.id, "catalog_role_id": role["id"]}
    )
    assert linked.status_code == 200, linked.text
    deleted = await admin.delete(f"/api/catalog/roles/{role['id']}")
    assert deleted.status_code == 200 and deleted.json() == {"deleted": True, "links_removed": 1}
    assert await db.get(CatalogRole, role["id"]) is None
    assert await db.get(EntitlementCatalogLink, entitlement.id) is None
    deleted_audit = await _audit(db, "catalog.custom_role_deleted")
    assert len(deleted_audit) == 1 and deleted_audit[0].details["links_removed"] == 1
    assert (await _audit(db, "catalog.custom_role_created"))[0].details["privileged"] is True
    assert len(await _audit(db, "catalog.custom_role_updated")) == 1


@pytest.mark.asyncio
async def test_custom_role_validation(admin) -> None:
    await admin.patch("/api/catalog/vendors/gitlab", json={"enabled": True})
    # Disabled vendor → 400 vendor_disabled.
    disabled = await admin.post(
        "/api/catalog/vendors/aws/roles", json=_custom_payload(name="IAM Auditor")
    )
    assert disabled.status_code == 400 and disabled.json()["detail"] == "vendor_disabled"
    # Privileged without a reason → 422.
    no_reason = await admin.post(
        "/api/catalog/vendors/gitlab/roles",
        json={"name": "Break Glass", "description": "Emergency access.", "privileged": True},
    )
    assert no_reason.status_code == 422
    # Duplicate key in the vendor → 409.
    assert (
        await admin.post(
            "/api/catalog/vendors/gitlab/roles",
            json=_custom_payload(key="owner", name="Our Owner"),
        )
    ).status_code == 409
    # Same name as an existing role (case-insensitive) → 409.
    assert (
        await admin.post(
            "/api/catalog/vendors/gitlab/roles",
            json=_custom_payload(name="OWNER"),
        )
    ).status_code == 409
    # Missing description → 422.
    assert (
        await admin.post(
            "/api/catalog/vendors/gitlab/roles",
            json={"name": "No description", "description": ""},
        )
    ).status_code == 422
    # Unknown vendor → 404.
    assert (
        await admin.post("/api/catalog/vendors/nope/roles", json=_custom_payload())
    ).status_code == 404


@pytest.mark.asyncio
async def test_custom_roles_are_dormant_with_their_vendor(admin, db) -> None:
    await admin.patch("/api/catalog/vendors/gitlab", json={"enabled": True})
    role = (await admin.post("/api/catalog/vendors/gitlab/roles", json=_custom_payload())).json()
    await admin.patch("/api/catalog/vendors/gitlab", json={"enabled": False})
    listed = (
        await admin.get("/api/catalog/roles", params={"vendor": "gitlab", "origin": "custom"})
    ).json()
    assert listed["total"] == 0 and (await db.get(CatalogRole, role["id"])) is not None
    refused = await admin.post(
        "/api/catalog/vendors/gitlab/roles", json=_custom_payload(name="Another")
    )
    assert refused.status_code == 400


@pytest.mark.asyncio
async def test_custom_role_unknown_id_and_audit_on_every_write(admin, db) -> None:
    assert (await admin.put("/api/catalog/roles/999999", json=_custom_payload())).status_code == 404
    assert (await admin.delete("/api/catalog/roles/999999")).status_code == 404
    assert not await _audit(db, "catalog.custom_role_updated")
