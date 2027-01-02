"""Verified export schemas: shipped data validation, staging loader, admin-only API.

The shipped files under ``app/data/export_schemas`` stage into ``source_export_schemas`` on
first access; the staged copy is editable by administrators only (descriptions, entitlement
columns, privileged flags) and can be reset to the verified copy.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import db as db_module
from app.core.security import hash_password
from app.db import get_db
from app.main import app
from app.models.audit import AuditEntry
from app.models.mixins import utcnow
from app.models.source_export_schema import SourceExportSchema
from app.models.user import User
from app.services.catalog.loader import DATA_DIR as CATALOG_DATA_DIR
from app.services.export_schemas import (
    DATA_DIR,
    load_export_schemas_sync,
    load_schema_documents,
)


def test_shipped_files_cover_every_role_catalog_vendor() -> None:
    """One verified schema per role-catalog vendor — the two catalogs move together."""
    schema_codes = {path.stem for path in DATA_DIR.glob("*.json")}
    catalog_codes = {path.stem for path in CATALOG_DATA_DIR.glob("*.json")} - {"sensitive-actions"}
    assert schema_codes == catalog_codes


def test_shipped_files_validate_and_carry_mapping_hints() -> None:
    """Every file validates on load; each names exactly one native_id column."""
    documents = load_schema_documents()
    assert len(documents) == 24
    for document in documents:
        assert document.columns, document.code
        assert sum(1 for c in document.columns if c.attribute == "native_id") == 1, document.code
        for column in document.columns:
            assert column.description, (document.code, column.name)
            if column.is_privileged:
                assert column.is_entitlement, (document.code, column.name)


async def test_loader_is_idempotent_and_preserves_edits(engine) -> None:
    """Second load is a no-op; an edited staged copy survives the reload."""
    from sqlalchemy.ext.asyncio import AsyncSession

    async with AsyncSession(engine) as session:
        first = await session.run_sync(load_export_schemas_sync)
        assert first.created == 24
        second = await session.run_sync(load_export_schemas_sync)
        assert second.created == 0
        assert second.updated == 0
        row = await session.get(SourceExportSchema, "github")
        assert row is not None
        assert row.columns == row.shipped
        staged = [dict(column) for column in row.columns]
        staged[0]["description"] = "Tenant-edited description"
        row.columns = staged
        row.updated_by = "admin"
        row.updated_at = utcnow()
        await session.commit()
        third = await session.run_sync(load_export_schemas_sync)
        await session.refresh(row)
        assert third.updated == 0
        assert row.columns[0]["description"] == "Tenant-edited description"
        assert row.shipped[0]["description"] != "Tenant-edited description"


@pytest_asyncio.fixture
async def api_clients(engine) -> AsyncIterator[dict[str, AsyncClient]]:
    """App bound to the test DB with an admin and a reviewer cookie jar each."""
    original_factory = db_module.SessionLocal
    db_module.SessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async def _override() -> AsyncIterator[AsyncSession]:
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
                    is_active=True,
                ),
            ]
        )
        await session.commit()

    clients: dict[str, AsyncClient] = {}
    for who in ("admin", "reviewer"):
        client = AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver")
        login = await client.post(
            "/api/auth/login", json={"username": who, "password": f"{who}-password"}
        )
        assert login.status_code == 200, login.text
        clients[who] = client
    yield clients
    for client in clients.values():
        await client.aclose()
    app.dependency_overrides.clear()
    db_module.SessionLocal = original_factory


async def test_list_requires_admin_and_seeds(api_clients: dict[str, AsyncClient]) -> None:
    reviewer, admin = api_clients["reviewer"], api_clients["admin"]
    forbidden = await reviewer.get("/api/sources/export-schemas")
    assert forbidden.status_code == 403
    response = await admin.get("/api/sources/export-schemas")
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 24
    codes = {item["code"] for item in body["items"]}
    assert {"github", "salesforce", "oracle-oci"} <= codes
    github = next(item for item in body["items"] if item["code"] == "github")
    assert github["edited"] is False
    assert github["columns"], "staged columns must be pre-populated from the shipped file"


async def test_put_is_admin_only_and_audited(api_clients: dict[str, AsyncClient]) -> None:
    reviewer, admin = api_clients["reviewer"], api_clients["admin"]
    current = (await admin.get("/api/sources/export-schemas")).json()["items"]
    github = next(item for item in current if item["code"] == "github")
    columns = [dict(column) for column in github["columns"]]
    columns[0]["description"] = "The member's GitHub login (edited)"

    forbidden = await reviewer.put("/api/sources/export-schemas/github", json={"columns": columns})
    assert forbidden.status_code == 403

    response = await admin.put("/api/sources/export-schemas/github", json={"columns": columns})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["edited"] is True
    assert body["updated_by"] == "admin"
    assert body["columns"][0]["description"] == "The member's GitHub login (edited)"
    assert body["columns"][0]["name"] == github["columns"][0]["name"], "names are not editable"

    # A different column set -> 422, not a silent reshaping of the verified schema.
    bad = [column for column in columns if column["name"] != github["columns"][0]["name"]]
    rejected = await admin.put("/api/sources/export-schemas/github", json={"columns": bad})
    assert rejected.status_code == 422

    # A privileged column must also be an entitlement column.
    invalid = [dict(column) for column in columns]
    invalid[1]["is_privileged"] = True
    invalid[1]["is_entitlement"] = False
    invalid_flag = await admin.put("/api/sources/export-schemas/github", json={"columns": invalid})
    assert invalid_flag.status_code == 422

    async with db_module.SessionLocal() as session:
        entries = (
            (
                await session.execute(
                    select(AuditEntry).where(AuditEntry.action == "source_export_schema.update")
                )
            )
            .scalars()
            .all()
        )
        assert len(entries) == 1
        assert entries[0].actor == "admin"
        assert entries[0].entity_id == "github"


async def test_reset_restores_shipped_copy(api_clients: dict[str, AsyncClient]) -> None:
    admin = api_clients["admin"]
    items = (await admin.get("/api/sources/export-schemas")).json()["items"]
    gitlab = next(item for item in items if item["code"] == "gitlab")
    columns = [dict(column) for column in gitlab["columns"]]
    columns[0]["is_privileged"] = not columns[0]["is_privileged"]
    await admin.put("/api/sources/export-schemas/gitlab", json={"columns": columns})

    reviewer_reset = await api_clients["reviewer"].post("/api/sources/export-schemas/gitlab/reset")
    assert reviewer_reset.status_code == 403

    reset = await admin.post("/api/sources/export-schemas/gitlab/reset")
    assert reset.status_code == 200
    body = reset.json()
    assert body["edited"] is False
    assert body["updated_by"] is None
    assert body["columns"] == gitlab["columns"], "reset restores the verified copy exactly"

    missing = await admin.post("/api/sources/export-schemas/not-a-vendor/reset")
    assert missing.status_code == 404


async def test_reload_refreshes_shipped_and_keeps_edits(
    api_clients: dict[str, AsyncClient],
) -> None:
    admin = api_clients["admin"]
    items = (await admin.get("/api/sources/export-schemas")).json()["items"]
    slack = next(item for item in items if item["code"] == "slack")
    columns = [dict(column) for column in slack["columns"]]
    columns[0]["description"] = "Edited by tenant"
    await admin.put("/api/sources/export-schemas/slack", json={"columns": columns})

    reload = await admin.post("/api/sources/export-schemas/reload")
    assert reload.status_code == 200

    after = (await admin.get("/api/sources/export-schemas")).json()["items"]
    slack_after = next(item for item in after if item["code"] == "slack")
    assert slack_after["columns"][0]["description"] == "Edited by tenant"
    assert slack_after["edited"] is True
