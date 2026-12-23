"""Audit hash-chain tests: appending, verification, tamper detection, export."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit, compute_hash, verify_chain

pytestmark = pytest.mark.asyncio


async def test_append_audit_chains_entries(db: AsyncSession):
    first = await append_audit(
        db, actor="admin", action="source.create", entity_type="source", entity_id=1
    )
    second = await append_audit(
        db, actor="admin", action="source.update", entity_type="source", entity_id=1
    )
    await db.commit()
    assert first.prev_hash == "0" * 64
    assert second.prev_hash == first.hash
    assert first.hash != second.hash
    assert first.hash == compute_hash(
        "0" * 64,
        {
            "id": first.id,
            "actor": "admin",
            "action": "source.create",
            "entity_type": "source",
            "entity_id": "1",
            "details": {},
            "created_at": first.created_at.isoformat(),
        },
    )


async def test_verify_chain_ok(db: AsyncSession):
    for index in range(5):
        await append_audit(
            db, actor="admin", action="test.action", entity_type="thing", entity_id=index
        )
    await db.commit()
    result = await verify_chain(db)
    assert result["ok"] is True
    assert result["checked"] == 5
    assert result["first_bad_id"] is None


async def test_verify_chain_detects_tampered_row(db: AsyncSession):
    for index in range(3):
        await append_audit(
            db, actor="admin", action="test.action", entity_type="thing", entity_id=index
        )
    await db.commit()
    await db.execute(text("UPDATE audit_entries SET actor = 'mallory' WHERE id = 2"))
    await db.commit()
    result = await verify_chain(db)
    assert result["ok"] is False
    assert result["first_bad_id"] == 2


async def test_verify_chain_detects_tampered_hash(db: AsyncSession):
    for index in range(2):
        await append_audit(
            db, actor="admin", action="test.action", entity_type="thing", entity_id=index
        )
    await db.commit()
    await db.execute(text("UPDATE audit_entries SET hash = 'deadbeef' WHERE id = 1"))
    await db.commit()
    result = await verify_chain(db)
    assert result["ok"] is False
    assert result["first_bad_id"] == 1


async def test_audit_details_redact_secrets(db: AsyncSession):
    entry = await append_audit(
        db,
        actor="admin",
        action="source.create",
        entity_type="source",
        entity_id=1,
        details={"name": "AD", "connector_secret": "super-secret", "password": "hunter2"},
    )
    await db.commit()
    assert entry.details["connector_secret"] == "***"
    assert entry.details["password"] == "***"
    assert entry.details["name"] == "AD"


async def test_append_audit_uses_system_actor_by_default(db: AsyncSession):
    entry = await append_audit(db, actor="", action="x", entity_type="y")
    await db.commit()
    assert entry.actor == "system"
