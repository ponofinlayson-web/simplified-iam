"""Every migration upgrades *and* downgrades, one step at a time, on SQLite and Postgres.

The walk proves the forward-only claim is paired with a working rollback path for development and
for the upgrade walk: apply all revisions, then downgrade one revision at a time to an empty
database, then upgrade one revision at a time back to head. SQLite drops columns through Alembic's
batch (table-recreate) mode, which every ``drop_column`` here already uses, so no step is skipped
on either dialect.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text

from alembic import command
from app.core.settings import get_settings


def _config() -> Config:
    return Config("alembic.ini")


def _revision_count(config: Config) -> int:
    return len(list(ScriptDirectory.from_config(config).walk_revisions()))


def _walk(config: Config) -> None:
    command.upgrade(config, "head")
    steps = _revision_count(config)
    for _ in range(steps):
        command.downgrade(config, "-1")
    for _ in range(steps):
        command.upgrade(config, "+1")


def test_migration_walk_sqlite(tmp_path: Path, monkeypatch) -> None:
    url = f"sqlite+aiosqlite:///{tmp_path / 'walk.db'}"
    monkeypatch.setattr(get_settings(), "database_url", url)
    config = _config()
    _walk(config)
    # The walk ends back at head.
    engine = create_engine(f"sqlite:///{tmp_path / 'walk.db'}")
    try:
        with engine.connect() as connection:
            version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar()
        # Phase L review/leaver tasks carry no entitlement, so the migrated column must be
        # nullable (0008 made it NOT NULL; 0010 documented the change but never applied it).
        columns = {c["name"]: c for c in inspect(engine).get_columns("remediation_tasks")}
        assert columns["entitlement_id"]["nullable"] is True
        # Phase P: entitlement owner columns exist after the full walk.
        p_columns = {c["name"] for c in inspect(engine).get_columns("entitlements")}
        assert {"owner_identity_id", "owner_locked"} <= p_columns
        # 0021: verified export schemas are staged by the walk's upgrade — one row
        # per shipped vendor file, proving the migration seeds through the real loader.
        with engine.connect() as connection:
            staged = connection.execute(text("SELECT COUNT(*) FROM source_export_schemas")).scalar()
        # Phase Q: remediation external-sync columns exist after the full walk.
        q_columns = {c["name"] for c in inspect(engine).get_columns("remediation_tasks")}
        assert {"external_system", "external_ref", "external_status"} <= q_columns
    finally:
        engine.dispose()
    assert version == "0022_q_integrations"
    assert staged == 24


@pytest.mark.skipif(
    "SIA_TEST_DATABASE_URL" not in os.environ,
    reason="set SIA_TEST_DATABASE_URL to run the migration walk against Postgres",
)
def test_migration_walk_postgres(monkeypatch) -> None:
    import asyncpg  # optional "postgres" extra

    base_url = os.environ["SIA_TEST_DATABASE_URL"]
    walk_url = base_url.rsplit("/", 1)[0] + "/sia_test_migrations"
    walk_dsn = walk_url.replace("+asyncpg", "")
    parsed = urlparse(walk_dsn)
    admin_dsn = urlunparse(parsed._replace(path="/postgres"))

    async def _recreate_db() -> None:
        admin = await asyncpg.connect(dsn=admin_dsn)
        try:
            await admin.execute("DROP DATABASE IF EXISTS sia_test_migrations")
            await admin.execute("CREATE DATABASE sia_test_migrations")
        finally:
            await admin.close()

    asyncio.run(_recreate_db())

    monkeypatch.setattr(get_settings(), "database_url", walk_url)
    config = _config()
    _walk(config)

    async def _read_version() -> str | None:
        connection = await asyncpg.connect(dsn=walk_dsn)
        try:
            return await connection.fetchval("SELECT version_num FROM alembic_version")
        finally:
            await connection.close()

    assert asyncio.run(_read_version()) == "0022_q_integrations"
