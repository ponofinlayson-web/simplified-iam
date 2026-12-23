"""Startup path: Alembic migrations applied from inside the running event loop."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import func, inspect, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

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
