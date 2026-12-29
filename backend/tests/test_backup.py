"""Backup: a consistent SQLite copy with a manifest, and no plaintext secret in the backup."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.backup as backup_module
from app.core.settings import get_settings
from app.db import Base, create_engine_for


async def test_backup_creates_consistent_copy_and_manifest(monkeypatch, tmp_path: Path) -> None:
    db_file = tmp_path / "data" / "app.db"
    db_file.parent.mkdir(parents=True)
    engine = create_engine_for(f"sqlite+aiosqlite:///{db_file}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with maker() as session:
        await session.execute(
            text(
                "INSERT INTO data_sources (name, source_type, is_authoritative, is_active, "
                "connector_config, account_schema, correlation_config, delete_guard_percent, "
                "connector_secret) "
                "VALUES ('s', 'web_api', 0, 1, '{}', '[]', '[]', 10, 'enc:v1:placeholder')"
            )
        )
        await session.execute(
            text(
                "INSERT INTO identities (username, display_name, lifecycle_state, manager_locked, "
                "attributes, is_active, risk_score, risk_level) "
                "VALUES ('alice', 'Alice', 'active', 0, '{}', 1, 0, 'none')"
            )
        )
        await session.commit()

    monkeypatch.setattr(backup_module, "SessionLocal", maker)
    monkeypatch.setattr(get_settings(), "database_url", f"sqlite+aiosqlite:///{db_file}")
    out = tmp_path / "backup"
    await backup_module.create_backup(out)

    # The backup is a valid SQLite database with the committed data.
    backup_file = next(out.glob("simplified-iam-*.db"))
    conn = sqlite3.connect(str(backup_file))
    try:
        assert conn.execute("SELECT COUNT(*) FROM data_sources").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM identities").fetchone()[0] == 1
    finally:
        conn.close()

    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["database"] == "sqlite"
    assert manifest["version"]
    assert manifest["counts"]["data_sources"] == 1
    assert (out / "sha256sums.txt").exists()

    # The data-dir manifest copy (for the readiness card) is also written.
    assert (db_file.parent / "manifest.json").exists()


async def test_backup_never_copies_the_secret_key(monkeypatch, tmp_path: Path) -> None:
    db_file = tmp_path / "data" / "app.db"
    db_file.parent.mkdir(parents=True)
    (db_file.parent / "secret.key").write_text("super-secret-material", encoding="utf-8")
    engine = create_engine_for(f"sqlite+aiosqlite:///{db_file}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    monkeypatch.setattr(backup_module, "SessionLocal", maker)
    monkeypatch.setattr(get_settings(), "database_url", f"sqlite+aiosqlite:///{db_file}")
    out = tmp_path / "backup"
    await backup_module.create_backup(out)

    for path in out.rglob("*"):
        assert path.name != "secret.key"
