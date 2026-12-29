"""Startup path: Alembic migrations applied from inside the running event loop."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import func, inspect, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.audit import append_audit, verify_chain
from app.db import create_engine_for
from app.main import _apply_migrations
from app.models.user import User


@pytest.fixture
async def startup_engine(tmp_path: Path):
    """Fresh file-backed engine the migration path can target directly."""
    target = create_engine_for(f"sqlite+aiosqlite:///{tmp_path / 'startup.db'}")
    yield target
    await target.dispose()


@pytest.mark.asyncio
async def test_startup_migrations_apply_inside_event_loop(startup_engine) -> None:
    """A fresh file DB gets the full schema via the lifespan migration path (regression).

    The lifespan runs after the loop has started, so this must not rely on ``asyncio.run``.
    """
    await _apply_migrations(startup_engine)
    async with startup_engine.connect() as connection:
        tables = await connection.run_sync(
            lambda sync_conn: set(inspect(sync_conn).get_table_names())
        )
        assert {
            "users",
            "identities",
            "identity_profiles",
            "data_sources",
            "source_files",
            "accounts",
            "account_entitlements",
            "entitlements",
            "sync_runs",
            "audit_entries",
            "audit_chain_head",
            "access_profiles",
        } <= tables
        version = (
            await connection.execute(text("SELECT version_num FROM alembic_version"))
        ).scalar()
        assert version, "alembic_version should be stamped after upgrade"


@pytest.mark.asyncio
async def test_startup_migrations_are_idempotent(startup_engine) -> None:
    """Running the startup migration twice does not fail or duplicate anything."""
    await _apply_migrations(startup_engine)
    await _apply_migrations(startup_engine)
    maker = async_sessionmaker(startup_engine, expire_on_commit=False, class_=AsyncSession)
    async with maker() as session:
        assert await session.scalar(func.count(User.id)) == 0


@pytest.mark.asyncio
async def test_phase_k_migration_creates_rules_branding_and_policy_columns(
    startup_engine,
) -> None:
    """Migration 0012 adds notification_rules + email_branding and the Phase K policy columns."""
    await _apply_migrations(startup_engine)
    async with startup_engine.connect() as connection:
        tables = await connection.run_sync(
            lambda sync_conn: set(inspect(sync_conn).get_table_names())
        )
        assert {"notification_rules", "email_branding"} <= tables
        policy_columns = await connection.run_sync(
            lambda sync_conn: {
                column["name"] for column in inspect(sync_conn).get_columns("notification_policies")
            }
        )
        assert {"digest", "repeat_while_pending_gt"} <= policy_columns


@pytest.mark.asyncio
async def test_chain_head_seeded_from_existing_tail_on_upgrade(tmp_path: Path) -> None:
    """An upgraded deployment with audit rows gets a head that continues the chain.

    Migration 0003 must adopt the current tail rather than GENESIS, otherwise every row written
    before the upgrade would fail verification afterwards.
    """
    target = create_engine_for(f"sqlite+aiosqlite:///{tmp_path / 'upgrade.db'}")
    await _apply_migrations(target)
    maker = async_sessionmaker(target, expire_on_commit=False, class_=AsyncSession)
    async with maker() as session:
        legacy = []
        for index in range(3):
            legacy.append(
                await append_audit(
                    session,
                    actor="legacy",
                    action="legacy.action",
                    entity_type="thing",
                    entity_id=index,
                )
            )
        await session.commit()
        # Rewind to the pre-0003 shape: a valid chain, but no head table.
        for table in ("campaign_items", "campaigns", "audit_chain_head"):
            await session.execute(text(f"DROP TABLE {table}"))
        await session.execute(text("UPDATE alembic_version SET version_num = '0002_ldap_pta'"))
        await session.commit()
    await target.dispose()

    # Re-open and re-run the migration path: 0003 now upgrades an existing chain.
    target = create_engine_for(f"sqlite+aiosqlite:///{tmp_path / 'upgrade.db'}")
    await _apply_migrations(target)
    maker = async_sessionmaker(target, expire_on_commit=False, class_=AsyncSession)
    async with maker() as session:
        head = await session.scalar(text("SELECT head_hash FROM audit_chain_head WHERE id = 1"))
        appended = await append_audit(
            session, actor="admin", action="after.upgrade", entity_type="thing", entity_id=9
        )
        await session.commit()
        result = await verify_chain(session)
    await target.dispose()

    assert head == legacy[-1].hash, head
    assert appended.prev_hash == legacy[-1].hash
    assert result == {"ok": True, "checked": 4, "first_bad_id": None}
