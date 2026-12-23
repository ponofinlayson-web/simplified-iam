"""Sync service and scheduler tests."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.mixins import utcnow
from app.models.source import DataSource, SourceFile
from app.models.sync import SyncRun
from app.services.sync_service import (
    SyncError,
    cancel_stale_runs,
    due_sources,
    list_runs,
    run_duration,
    run_sync,
    scheduler_tick,
)

CONFIG = {
    "delimiter": ",",
    "has_header": True,
    "multi_value_sep": ";",
    "columns": ["id", "name", "email", "groups"],
    "mapping": {
        "native_id": "id",
        "account_name": "name",
        "email": "email",
        "entitlements": ["groups"],
    },
}


async def make_source(
    db: AsyncSession, *, filename: str = "employees.csv", content: bytes | None = None
) -> DataSource:
    source = DataSource(
        name="Employees",
        source_type="delimited_file",
        is_authoritative=False,
        connector_config=CONFIG,
    )
    db.add(source)
    await db.flush()
    db.add(
        SourceFile(
            source_id=source.id,
            filename=filename,
            content=content or b"id,name,email,groups\n1,Alice,alice@example.com,admins\n",
        )
    )
    await db.commit()
    return source


async def test_run_sync_success_records_run_and_audit(db: AsyncSession):
    source = await make_source(db)
    run = await run_sync(db, source, trigger="manual", actor="admin")
    assert run.status == "success"
    assert run.stats["accounts_seen"] == 1
    assert run.stats["accounts_created"] == 1
    assert run.stats["entitlements_created"] == 1
    assert any("Parsed 1 records" in line for line in run.logs)
    runs, total = await list_runs(db, source.id)
    assert total == 1
    assert runs[0].status == "success"


async def test_run_sync_without_file_fails(db: AsyncSession):
    source = await make_source(db)
    source_id = source.id
    await db.execute(SourceFile.__table__.delete().where(SourceFile.source_id == source_id))
    await db.commit()
    with pytest.raises(SyncError, match="No file uploaded"):
        await run_sync(db, source, trigger="manual")
    runs, total = await list_runs(db, source_id)
    assert total == 1
    assert runs[0].status == "failed"
    assert "No file uploaded" in runs[0].error


async def test_run_sync_rejects_concurrent_run(db: AsyncSession):
    source = await make_source(db)
    db.add(
        SyncRun(
            source_id=source.id,
            status="running",
            trigger="manual",
            started_at=utcnow(),
            stats={},
            logs=[],
        )
    )
    await db.commit()
    with pytest.raises(SyncError, match="already in progress"):
        await run_sync(db, source, trigger="manual")


async def test_scheduler_tick_picks_up_due_sources(db: AsyncSession):
    source = await make_source(db)
    source.sync_interval_minutes = 60
    source.next_sync_at = utcnow() - timedelta(minutes=1)
    await db.commit()
    assert len(await due_sources(db)) == 1
    started = await scheduler_tick(db)
    assert started == 1
    runs, total = await list_runs(db, source.id)
    assert total == 1
    assert runs[0].trigger == "schedule"
    assert runs[0].status == "success"
    assert len(await due_sources(db)) == 0


async def test_scheduler_tick_ignores_not_due_sources(db: AsyncSession):
    source = await make_source(db)
    source.sync_interval_minutes = 60
    source.next_sync_at = utcnow() + timedelta(minutes=30)
    await db.commit()
    assert await scheduler_tick(db) == 0


async def test_scheduler_tick_skips_inactive_sources(db: AsyncSession):
    source = await make_source(db)
    source.sync_interval_minutes = 60
    source.next_sync_at = utcnow() - timedelta(minutes=1)
    source.is_active = False
    await db.commit()
    assert await scheduler_tick(db) == 0


async def test_cancel_stale_runs(db: AsyncSession):
    source = await make_source(db)
    db.add(
        SyncRun(
            source_id=source.id,
            status="running",
            trigger="manual",
            started_at=utcnow() - timedelta(hours=2),
            stats={},
            logs=[],
        )
    )
    await db.commit()
    cancelled = await cancel_stale_runs(db, older_than_minutes=60)
    assert cancelled == 1
    runs, _ = await list_runs(db, source.id)
    assert runs[0].status == "cancelled"


def test_run_duration():
    run = SyncRun(started_at=utcnow(), finished_at=None)
    assert run_duration(run) is None
    started = utcnow()
    run = SyncRun(started_at=started, finished_at=started)
    assert run_duration(run) == 0.0
