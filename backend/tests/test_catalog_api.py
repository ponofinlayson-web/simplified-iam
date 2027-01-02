"""Catalog API: RBAC on every route, audit on every write, reload diff, CSV, payload key sets."""

from __future__ import annotations

import csv
import io
from collections.abc import AsyncIterator
from datetime import timedelta

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.db as db_module
from app.core.security import hash_password
from app.db import get_db
from app.main import app
from app.models.campaign import Campaign, CampaignItem
from app.models.catalog import CatalogRole, CatalogSettings
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.models.mixins import utcnow
from app.models.source import DataSource
from app.models.user import User

VENDOR_KEYS = {
    "code",
    "vendor",
    "product",
    "role_count",
    "privileged_count",
    "description_license",
    "reviewed_at",
    "docs_url",
    "enabled",
}
ROLE_LIST_KEYS = {
    "id",
    "vendor_code",
    "vendor",
    "product",
    "name",
    "category",
    "tier",
    "privileged",
    "privileged_basis",
    "is_default",
    "linked_count",
    "reviewed_at",
    "docs_url",
    "origin",
}
ROLE_DETAIL_KEYS = ROLE_LIST_KEYS | {
    "key",
    "description",
    "summary",
    "privileged_detail",
    "rationale",
    "source_url",
    "attributes",
    "actions",
    "retired",
    "override",
    "linked",
}
WRITE_ACTIONS = {
    "catalog.link",
    "catalog.unlink",
    "catalog.override",
    "catalog.settings",
    "catalog.reload",
    "catalog.apply",
}


@pytest_asyncio.fixture
async def catalog_app(engine):
    """App bound to the test DB with admin, auditor and reviewer users."""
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
                    username="auditor",
                    email="auditor@example.com",
                    password_hash=hash_password("auditor-password"),
                    role="auditor",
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
async def admin(catalog_app) -> AsyncIterator[AsyncClient]:
    """Each role gets its own cookie jar so a later login never replaces an earlier one."""
    async with _client() as ac:
        await _login(ac, "admin", "admin-password")
        yield ac


@pytest_asyncio.fixture
async def auditor(catalog_app) -> AsyncIterator[AsyncClient]:
    async with _client() as ac:
        await _login(ac, "auditor", "auditor-password")
        yield ac


@pytest_asyncio.fixture
async def reviewer(catalog_app) -> AsyncIterator[AsyncClient]:
    async with _client() as ac:
        await _login(ac, "reviewer", "reviewer-password")
        yield ac


async def _make_source(db: AsyncSession, source_type: str = "entra") -> DataSource:
    source = DataSource(name=f"{source_type}-src", source_type=source_type, connector_config={})
    db.add(source)
    await db.flush()
    return source


async def _audit_actions(db: AsyncSession) -> list[str]:
    from app.models.audit import AuditEntry

    rows = (await db.execute(select(AuditEntry.action).order_by(AuditEntry.id))).scalars().all()
    return list(rows)


# ---------------------------------------------------------------------------------------------
# Reads: every authenticated role; payload key sets pinned (frontend renders field by field)
# ---------------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_vendors_payload_for_every_role(admin, auditor, reviewer) -> None:
    for client in (admin, auditor, reviewer):
        response = await client.get("/api/catalog/vendors")
        assert response.status_code == 200, response.text
        body = response.json()
        assert set(body) == {"items", "total"}
        assert body["total"] >= 4
        assert len(body["items"]) == body["total"]
        for item in body["items"]:
            assert set(item) == VENDOR_KEYS, item.keys()
        entra = next(item for item in body["items"] if item["code"] == "microsoft-entra-id")
        assert entra["role_count"] >= 140
        assert entra["privileged_count"] >= 20
        assert entra["description_license"] == "cc-by-4.0"


@pytest.mark.asyncio
async def test_meta_and_rules(admin) -> None:
    meta = (await admin.get("/api/catalog/meta")).json()
    assert set(meta) == {"version", "loaded_at", "role_count"}
    assert meta["role_count"] == 215
    rules = (await admin.get("/api/catalog/rules")).json()
    # Pinned key set: the Role Catalog page renders the rule set from these fields.
    assert set(rules) == {
        "schema_version",
        "description",
        "source_url",
        "scope_namespace",
        "include",
        "exclude",
    }
    assert rules["include"] and rules["exclude"]
    assert rules["scope_namespace"] == "microsoft.directory"
    assert rules["source_url"].startswith("https://learn.microsoft.com/")


@pytest.mark.asyncio
async def test_roles_list_filters_and_keys(admin) -> None:
    response = await admin.get("/api/catalog/roles", params={"limit": 5})
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"items", "total"} and body["total"] == 215
    for item in body["items"]:
        assert set(item) == ROLE_LIST_KEYS, item.keys()
    privileged = (
        await admin.get("/api/catalog/roles", params={"privileged": "true", "limit": 100})
    ).json()
    assert 50 <= privileged["total"] <= 70
    assert all(item["privileged"] for item in privileged["items"])
    reader = (
        await admin.get(
            "/api/catalog/roles", params={"vendor": "microsoft-entra-id", "q": "Global Reader"}
        )
    ).json()
    # Exact name hits rank first even though other descriptions mention the role.
    assert (
        reader["items"][0]["name"] == "Global Reader" and reader["items"][0]["privileged"] is False
    )
    tiers = (await admin.get("/api/catalog/roles", params={"tier": "owner"})).json()
    assert tiers["total"] >= 4 and all(item["tier"] == "owner" for item in tiers["items"])
    search = (await admin.get("/api/catalog/roles", params={"q": "slack"})).json()
    assert search["total"] == 30 and all(item["vendor_code"] == "slack" for item in search["items"])


@pytest.mark.asyncio
async def test_role_detail_with_actions_and_override(admin) -> None:
    role_id = (
        await admin.get(
            "/api/catalog/roles",
            params={"vendor": "microsoft-entra-id", "q": "Global Administrator"},
        )
    ).json()["items"][0]["id"]
    detail = (await admin.get(f"/api/catalog/roles/{role_id}")).json()
    assert set(detail) == ROLE_DETAIL_KEYS
    assert detail["privileged"] is True and detail["privileged_basis"] == "sensitive_action"
    assert any(action.startswith("microsoft.directory/") for action in detail["actions"])
    assert detail["override"] is None and detail["linked"] == []
    assert detail["source_url"].startswith("https://learn.microsoft.com/")
    missing = await admin.get("/api/catalog/roles/999999")
    assert missing.status_code == 404 and "detail" in missing.json()


@pytest.mark.asyncio
async def test_role_detail_lists_linked_entitlements(admin, db) -> None:
    source = await _make_source(db)
    entitlement = Entitlement(
        source_id=source.id, name="Global Administrator", entitlement_type="role"
    )
    db.add(entitlement)
    await db.commit()
    await admin.post("/api/catalog/auto-link", json={"source_id": source.id, "dry_run": False})
    role_id = (
        await admin.get(
            "/api/catalog/roles",
            params={"q": "Global Administrator", "vendor": "microsoft-entra-id"},
        )
    ).json()["items"][0]["id"]
    detail = (await admin.get(f"/api/catalog/roles/{role_id}")).json()
    assert detail["linked_count"] == 1
    linked = detail["linked"][0]
    assert {
        "id",
        "name",
        "source_id",
        "source_name",
        "is_privileged",
        "link_method",
        "confidence",
        "dismissed",
    } <= set(linked)
    assert linked["name"] == "Global Administrator" and linked["is_privileged"] is True
    page = (await admin.get(f"/api/catalog/roles/{role_id}/entitlements")).json()
    assert page["total"] == 1 and page["items"][0]["id"] == entitlement.id


@pytest.mark.asyncio
async def test_suggest_returns_ranked_candidates(admin, db) -> None:
    source = await _make_source(db)
    entitlement = Entitlement(
        source_id=source.id,
        name="User Administrator",
        entitlement_type="role",
        attributes={"catalog_key": "microsoft-entra-id/62e90394-69f5-4237-9190-012177145e10"},
    )
    db.add(entitlement)
    await db.commit()
    out = (
        await admin.get("/api/catalog/suggest", params={"entitlement_id": entitlement.id})
    ).json()
    assert out and out[0]["method"] == "catalog_key" and out[0]["confidence"] == 1.0
    assert out[0]["role_name"] == "Global Administrator" and out[0]["privileged"] is True
    assert out[1]["method"] == "exact_name" and out[1]["role_name"] == "User Administrator"
    assert {
        "role_id",
        "vendor_code",
        "vendor",
        "product",
        "role_name",
        "confidence",
        "reason",
        "method",
        "privileged",
    } == set(out[0])
    missing = await admin.get("/api/catalog/suggest", params={"entitlement_id": 999999})
    assert missing.status_code == 404


@pytest.mark.asyncio
async def test_suggestions_endpoint_lists_pending(admin, db) -> None:
    await admin.get("/api/catalog/vendors")  # seeds the catalog and the settings row
    source = await _make_source(db, "ldap")
    settings = await db.get(CatalogSettings, 1)
    assert settings is not None
    settings.naming_patterns = {"ldap": [r"^(?i)(?:AAD|Entra)[-_ .](.+)$"]}
    entitlement = Entitlement(
        source_id=source.id, name="AAD-Global Administrator", entitlement_type="group"
    )
    db.add(entitlement)
    await db.commit()
    stats = (
        await admin.post("/api/catalog/auto-link", json={"source_id": source.id, "dry_run": False})
    ).json()
    assert stats["suggested"] == 1 and stats["linked"] == 0
    pending = (await admin.get("/api/catalog/suggestions", params={"source_id": source.id})).json()
    assert pending["total"] == 1
    item = pending["items"][0]
    assert item["entitlement_id"] == entitlement.id and item["role_name"] == "Global Administrator"
    assert item["confidence"] == 0.6
    # Accept: it becomes a real link with effects.
    accepted = await admin.post(f"/api/catalog/links/{entitlement.id}/accept")
    assert accepted.status_code == 200
    await db.refresh(entitlement)
    assert entitlement.is_privileged is True
    assert (await admin.get("/api/catalog/suggestions", params={"source_id": source.id})).json()[
        "total"
    ] == 0


# ---------------------------------------------------------------------------------------------
# Writes: admin only; auditors read-only; every write audited
# ---------------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_write_routes_are_admin_only(auditor, reviewer, db) -> None:
    await auditor.get("/api/catalog/vendors")  # seeds the catalog
    source = await _make_source(db)
    entitlement = Entitlement(source_id=source.id, name="X", entitlement_type="group")
    db.add(entitlement)
    role = await db.scalar(select(CatalogRole).where(CatalogRole.name == "Global Reader"))
    await db.commit()
    for client in (auditor, reviewer):
        assert (
            await client.post(
                "/api/catalog/links",
                json={"entitlement_id": entitlement.id, "catalog_role_id": role.id},
            )
        ).status_code == 403
        assert (await client.delete(f"/api/catalog/links/{entitlement.id}")).status_code == 403
        assert (
            await client.post("/api/catalog/auto-link", json={"source_id": source.id})
        ).status_code == 403
        assert (
            await client.put(f"/api/catalog/roles/{role.id}/override", json={"privileged": True})
        ).status_code == 403
        assert (
            await client.put("/api/catalog/settings", json={"auto_link_enabled": False})
        ).status_code == 403
        assert (await client.post("/api/catalog/reload")).status_code == 403
    assert (await auditor.get("/api/catalog/export.csv")).status_code == 200
    assert (await reviewer.get("/api/catalog/export.csv")).status_code == 403
    assert (await auditor.get("/api/catalog/settings")).status_code == 200
    # Nothing was written.
    assert "catalog.link" not in await _audit_actions(db)


@pytest.mark.asyncio
async def test_anonymous_cannot_read(catalog_app) -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as anon:
        assert (await anon.get("/api/catalog/vendors")).status_code == 401
        assert (await anon.get("/api/catalog/roles")).status_code == 401


@pytest.mark.asyncio
async def test_manual_link_effects_and_unlink(admin, db) -> None:
    await admin.get("/api/catalog/vendors")
    source = await _make_source(db)
    entitlement = Entitlement(source_id=source.id, name="Helpdesk", entitlement_type="group")
    db.add(entitlement)
    role = await db.scalar(select(CatalogRole).where(CatalogRole.name == "Helpdesk Administrator"))
    await db.commit()
    out = (
        await admin.post(
            "/api/catalog/links",
            json={"entitlement_id": entitlement.id, "catalog_role_id": role.id},
        )
    ).json()
    assert out["privileged"] is True and out["link_method"] == "manual"
    await db.refresh(entitlement)
    assert entitlement.is_privileged is True
    assert entitlement.description.startswith("Per Microsoft Entra ID:")
    assert entitlement.attributes["catalog_role_key"] == "microsoft-entra-id/" + role.key
    assert (
        await admin.post(
            "/api/catalog/links", json={"entitlement_id": 999, "catalog_role_id": role.id}
        )
    ).status_code == 404
    assert (
        await admin.post(
            "/api/catalog/links", json={"entitlement_id": entitlement.id, "catalog_role_id": 999}
        )
    ).status_code == 404
    unlinked = await admin.delete(f"/api/catalog/links/{entitlement.id}")
    assert unlinked.status_code == 200
    await db.refresh(entitlement)
    assert entitlement.is_privileged is True  # unlink never downgrades either
    assert "catalog_role_key" not in entitlement.attributes
    assert (await admin.delete(f"/api/catalog/links/{entitlement.id}")).status_code == 404
    actions = await _audit_actions(db)
    assert actions.count("catalog.link") == 1 and actions.count("catalog.unlink") == 1


@pytest.mark.asyncio
async def test_override_flips_effective_flag_without_touching_shipped_data(admin, db) -> None:
    await admin.get("/api/catalog/vendors")
    role = await db.scalar(select(CatalogRole).where(CatalogRole.name == "Global Reader"))
    assert role.privileged is False
    out = (
        await admin.put(
            f"/api/catalog/roles/{role.id}/override",
            json={"privileged": True, "notes": "Tenant policy"},
        )
    ).json()
    assert out == {
        "catalog_role_id": role.id,
        "shipped_privileged": False,
        "effective_privileged": True,
    }
    detail = (await admin.get(f"/api/catalog/roles/{role.id}")).json()
    assert detail["privileged"] is True and detail["privileged_basis"] is None
    assert (
        detail["override"]["privileged"] is True and detail["override"]["notes"] == "Tenant policy"
    )
    await db.refresh(role)
    assert role.privileged is False  # shipped data untouched
    # The list filter uses the effective flag.
    listing = (await admin.get("/api/catalog/roles", params={"q": "Global Reader"})).json()
    assert listing["items"][0]["privileged"] is True
    cleared = (
        await admin.put(f"/api/catalog/roles/{role.id}/override", json={"privileged": None})
    ).json()
    assert cleared["effective_privileged"] is False
    detail = (await admin.get(f"/api/catalog/roles/{role.id}")).json()
    assert detail["override"] is None and detail["privileged"] is False
    assert (await _audit_actions(db)).count("catalog.override") == 2
    assert (
        await admin.put("/api/catalog/roles/999/override", json={"privileged": True})
    ).status_code == 404


@pytest.mark.asyncio
async def test_override_respected_by_link_effects(admin, db) -> None:
    """A tenant override to false stops a shipped-privileged role from flagging entitlements."""
    await admin.get("/api/catalog/vendors")
    role = await db.scalar(select(CatalogRole).where(CatalogRole.name == "Helpdesk Administrator"))
    await admin.put(f"/api/catalog/roles/{role.id}/override", json={"privileged": False})
    source = await _make_source(db)
    entitlement = Entitlement(source_id=source.id, name="Helpdesk", entitlement_type="group")
    db.add(entitlement)
    await db.commit()
    await admin.post(
        "/api/catalog/links", json={"entitlement_id": entitlement.id, "catalog_role_id": role.id}
    )
    await db.refresh(entitlement)
    assert entitlement.is_privileged is False


@pytest.mark.asyncio
async def test_auto_link_preview_then_apply(admin, db) -> None:
    source = await _make_source(db)
    for name in ("User Administrator", "Reports Reader", "Unrelated Group"):
        db.add(Entitlement(source_id=source.id, name=name, entitlement_type="role"))
    await db.commit()
    preview = (
        await admin.post("/api/catalog/auto-link", json={"source_id": source.id, "dry_run": True})
    ).json()
    assert preview == {"dry_run": True, "linked": 2, "flagged": 1, "suggested": 0}
    assert "catalog.apply" not in await _audit_actions(db)
    applied = (
        await admin.post("/api/catalog/auto-link", json={"source_id": source.id, "dry_run": False})
    ).json()
    assert applied == {"dry_run": False, "linked": 2, "flagged": 1, "suggested": 0}
    privileged_count = await db.scalar(
        select(func.count()).select_from(Entitlement).where(Entitlement.is_privileged.is_(True))
    )
    assert privileged_count == 1
    actions = await _audit_actions(db)
    assert actions.count("catalog.apply") == 1 and actions.count("catalog.link") == 2
    again = (
        await admin.post("/api/catalog/auto-link", json={"source_id": source.id, "dry_run": False})
    ).json()
    assert again["linked"] == 0
    assert (await admin.post("/api/catalog/auto-link", json={"source_id": 999})).status_code == 404


@pytest.mark.asyncio
async def test_settings_roundtrip_and_audit(admin, db) -> None:
    current = (await admin.get("/api/catalog/settings")).json()
    assert set(current) == {"auto_link_enabled", "sync_privileged", "naming_patterns", "updated_at"}
    assert current["auto_link_enabled"] is True and current["sync_privileged"] is True
    updated = (
        await admin.put(
            "/api/catalog/settings",
            json={
                "auto_link_enabled": False,
                "naming_patterns": {"ldap": ["^(?i)(?:AAD|Entra)[-_ .](.+)$"]},
            },
        )
    ).json()
    assert updated["auto_link_enabled"] is False
    assert updated["sync_privileged"] is True  # untouched when omitted
    assert updated["naming_patterns"] == {"ldap": ["^(?i)(?:AAD|Entra)[-_ .](.+)$"]}
    # auto_link_enabled=False: auto-link only records suggestions/does not link.
    source = await _make_source(db)
    db.add(Entitlement(source_id=source.id, name="User Administrator", entitlement_type="role"))
    await db.commit()
    stats = (
        await admin.post("/api/catalog/auto-link", json={"source_id": source.id, "dry_run": False})
    ).json()
    assert stats["linked"] == 0
    assert (await _audit_actions(db)).count("catalog.settings") == 1


@pytest.mark.asyncio
async def test_reload_returns_diff(admin, db) -> None:
    out = (await admin.post("/api/catalog/reload")).json()
    assert set(out) == {
        "loaded",
        "version",
        "role_count",
        "created",
        "updated",
        "retired",
        "unchanged",
        "vendors",
    }
    assert out["loaded"] is True and out["role_count"] == 215
    assert out["created"] == 0 and out["updated"] == 0 and out["retired"] == 0
    assert out["unchanged"] == 379  # every shipped row, enabled or not
    # ``vendors`` is the per-vendor *shipped* count (all twenty-four files); ``role_count`` is the
    # active total (enabled vendors only).
    assert sum(out["vendors"].values()) == 379 and out["vendors"]["atlassian"] == 6
    assert (await _audit_actions(db)).count("catalog.reload") == 1


@pytest.mark.asyncio
async def test_csv_export(auditor, db) -> None:
    response = await auditor.get("/api/catalog/export.csv")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    rows = list(csv.reader(io.StringIO(response.text)))
    assert rows[0][:5] == ["vendor", "product", "role", "key", "origin"]
    assert "effective_privileged" in rows[0] and "basis" in rows[0]
    assert len(rows) == 1 + 215
    global_admin = next(row for row in rows[1:] if row[2] == "Global Administrator")
    assert global_admin[0] == "Microsoft" and global_admin[7] == "true"
    assert global_admin[4] == "native" and global_admin[9] == "sensitive_action"


# ---------------------------------------------------------------------------------------------
# Item serializers the UI renders field by field (entitlements, campaign items, access profiles)
# ---------------------------------------------------------------------------------------------

ENTITLEMENT_KEYS = {
    "id",
    "source_id",
    "name",
    "display_name",
    "description",
    "entitlement_type",
    "is_privileged",
    "attributes",
    "holder_count",
    "effective_privileged",
    "privileged_source",
    "catalog",
    # Phase P: editable entitlement owner (multi-stage reviewer resolution).
    "owner_identity_id",
    "owner_locked",
}
CATALOG_SUMMARY_KEYS = {
    "catalog_role_id",
    "role_name",
    "vendor_code",
    "vendor",
    "product",
    "privileged",
    "privileged_basis",
    "link_method",
    "confidence",
    "description",
    "source_url",
}


async def test_entitlement_serializer_carries_catalog_summary(admin, db) -> None:
    await admin.get("/api/catalog/vendors")  # lazy seed
    source = await _make_source(db)
    linked = Entitlement(source_id=source.id, name="User Administrator", entitlement_type="role")
    plain = Entitlement(source_id=source.id, name="Everyone", entitlement_type="group")
    db.add_all([linked, plain])
    await db.commit()
    role_id = (
        await db.execute(
            select(CatalogRole.id).where(
                CatalogRole.vendor_code == "microsoft-entra-id",
                CatalogRole.name == "User Administrator",
            )
        )
    ).scalar_one()
    response = await admin.post(
        "/api/catalog/links", json={"entitlement_id": linked.id, "catalog_role_id": role_id}
    )
    assert response.status_code == 200, response.text

    items = {
        item["name"]: item
        for item in (await admin.get("/api/entitlements", params={"limit": 50})).json()["items"]
    }
    assert set(items["User Administrator"]) == ENTITLEMENT_KEYS
    assert set(items["Everyone"]) == ENTITLEMENT_KEYS
    assert items["Everyone"]["catalog"] is None
    assert items["Everyone"]["privileged_source"] == "entitlement"
    summary = items["User Administrator"]["catalog"]
    assert set(summary) == CATALOG_SUMMARY_KEYS
    assert (
        summary["role_name"] == "User Administrator"
        and summary["vendor_code"] == "microsoft-entra-id"
    )
    assert summary["privileged"] is True and summary["link_method"] == "manual"
    assert items["User Administrator"]["is_privileged"] is True
    assert items["User Administrator"]["privileged_source"] == "catalog"

    detail = (await admin.get(f"/api/entitlements/{linked.id}")).json()
    assert (
        set(detail) == ENTITLEMENT_KEYS and detail["catalog"]["role_name"] == "User Administrator"
    )

    # The vendor-role filter narrows to entitlements linked to that vendor's catalog.
    filtered = (
        await admin.get("/api/entitlements", params={"vendor_role": "microsoft-entra-id"})
    ).json()
    assert [item["name"] for item in filtered["items"]] == ["User Administrator"]


async def test_campaign_item_serializer_keys(admin, db) -> None:
    await admin.get("/api/catalog/vendors")  # lazy seed
    source = await _make_source(db)
    entitlement = Entitlement(
        source_id=source.id, name="Global Administrator", entitlement_type="role"
    )
    db.add(entitlement)
    await db.commit()
    role_id = (
        await db.execute(select(CatalogRole.id).where(CatalogRole.name == "Global Administrator"))
    ).scalar_one()
    linked = await admin.post(
        "/api/catalog/links",
        json={"entitlement_id": entitlement.id, "catalog_role_id": role_id},
    )
    assert linked.status_code == 200, linked.text
    identity = Identity(username="alice", display_name="Alice")
    campaign = Campaign(
        name="Q1 access review",
        status="active",
        scope={"source_id": source.id},
        due_at=utcnow() + timedelta(days=7),
    )
    db.add_all([identity, campaign])
    await db.flush()
    db.add(
        CampaignItem(
            campaign_id=campaign.id, identity_id=identity.id, entitlement_id=entitlement.id
        )
    )
    await db.commit()

    item = (await admin.get(f"/api/campaigns/{campaign.id}/items")).json()["items"][0]
    assert {"privileged_source", "catalog", "is_privileged"} <= set(item)
    assert item["privileged_source"] == "catalog"
    assert set(item["catalog"]) == CATALOG_SUMMARY_KEYS
    assert item["catalog"]["role_name"] == "Global Administrator"

    queue = (await admin.get("/api/reviews/queue")).json()["items"]
    assert queue and queue[0]["item"]["catalog"]["role_name"] == "Global Administrator"
    assert queue[0]["item"]["privileged_source"] == "catalog"


async def test_access_profile_serializer_privileged_via_catalog(admin, db) -> None:
    await admin.get("/api/catalog/vendors")  # lazy seed
    source = await _make_source(db)
    entitlement = Entitlement(
        source_id=source.id, name="User Administrator", entitlement_type="role"
    )
    db.add(entitlement)
    await db.commit()
    role_id = (
        await db.execute(
            select(CatalogRole.id).where(
                CatalogRole.vendor_code == "microsoft-entra-id",
                CatalogRole.name == "User Administrator",
            )
        )
    ).scalar_one()
    assert (
        await admin.post(
            "/api/catalog/links",
            json={"entitlement_id": entitlement.id, "catalog_role_id": role_id},
        )
    ).status_code == 200
    created = await admin.post(
        "/api/access-profiles",
        json={"name": "User admins", "source_id": source.id, "entitlement_ids": [entitlement.id]},
    )
    assert created.status_code in (200, 201), created.text
    profile_id = created.json()["id"]

    detail = (await admin.get(f"/api/access-profiles/{profile_id}")).json()
    assert [role["role_name"] for role in detail["privileged_via_catalog"]] == [
        "User Administrator"
    ]
    assert detail["privileged_via_catalog"][0]["privileged"] is True
