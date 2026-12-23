"""Sync orchestration: run lifecycle, snapshot fetch, apply, audit and scheduler."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.models.mixins import utcnow
from app.models.source import DataSource, SourceFile
from app.models.sync import EMPTY_STATS, SyncRun
from app.schemas.source import DelimitedFileConfig
from app.services.aggregation import AggregationError, apply_snapshot
from app.services.connectors.delimited_file import parse_records as parse_file
from app.services.connectors.delimited_file import preview_file
from app.services.correlation import correlate_source

logger = logging.getLogger("simplified-iam.sync")

MAX_LOG_LINES = 200


class SyncError(RuntimeError):
    """Raised when a sync cannot be started or completed."""


def _merge_stats(**overrides: int) -> dict[str, int]:
    stats = dict(EMPTY_STATS)
    stats.update({key: int(value) for key, value in overrides.items()})
    return stats


def _append_log(run: SyncRun, line: str) -> None:
    run.logs = (run.logs or [])[-(MAX_LOG_LINES - 1) :] + [line]


async def _claim_run(db: AsyncSession, source: DataSource, trigger: str) -> SyncRun | None:
    """Create a running SyncRun, or None when the source already has one in flight."""
    source_id = source.id
    if trigger == "schedule":
        pending = await db.scalar(
            select(SyncRun.id).where(
                SyncRun.source_id == source_id, SyncRun.status.in_(("pending", "running"))
            )
        )
        if pending is not None:
            return None
    run = SyncRun(
        source_id=source_id,
        status="running",
        trigger=trigger,
        started_at=utcnow(),
        stats=dict(EMPTY_STATS),
        logs=[],
    )
    db.add(run)
    try:
        await db.flush()
    except Exception:
        await db.rollback()
        logger.info("Sync for source %s already in flight", source_id)
        return None
    return run


async def _finish(db: AsyncSession, run: SyncRun, *, status: str, error: str | None = None) -> None:
    run.status = status
    run.finished_at = utcnow()
    run.error = error
    if error:
        _append_log(run, f"ERROR: {error}")
    await db.flush()


async def _load_snapshot(source: DataSource, db: AsyncSession) -> tuple[list[Any], str]:
    """Fetch the latest stored file for a source and parse it into records."""
    source_file = await db.scalar(
        select(SourceFile)
        .where(SourceFile.source_id == source.id)
        .order_by(SourceFile.id.desc())
        .limit(1)
    )
    if source_file is None:
        raise SyncError("No file uploaded for this source yet")
    config = DelimitedFileConfig.model_validate(source.connector_config)
    records = parse_file(source_file.content, source_file.filename, config)
    return records, source_file.filename


async def run_sync(
    db: AsyncSession,
    source: DataSource,
    *,
    trigger: str = "manual",
    actor: str = "system",
    ip_address: str | None = None,
) -> SyncRun:
    """Execute one aggregation run for a source (records SyncRun + audit entry)."""
    run = await _claim_run(db, source, trigger)
    if run is None:
        raise SyncError("A sync run is already in progress for this source")
    _append_log(run, f"Started {trigger} sync for source '{source.name}'")
    try:
        records, filename = await _load_snapshot(source, db)
        _append_log(run, f"Parsed {len(records)} records from {filename}")
        result = await apply_snapshot(db, source, records, run_id=run.id)
        linked = await correlate_source(db, source.id, source.correlation_config)
        result.accounts_linked += linked
        _append_log(run, f"Correlated {linked} account(s)")
        run.stats = result.as_stats()
        for line in result.logs:
            _append_log(run, line)
        await _finish(db, run, status="success")
        source.last_sync_at = utcnow()
        source.next_sync_at = (
            utcnow() + timedelta(minutes=source.sync_interval_minutes)
            if source.sync_interval_minutes
            else None
        )
        await append_audit(
            db,
            actor=actor,
            action="sync.run",
            entity_type="sync_run",
            entity_id=run.id,
            details={
                "source_id": source.id,
                "source_name": source.name,
                "trigger": trigger,
                "status": "success",
                "stats": run.stats,
            },
            ip_address=ip_address,
        )
        await db.commit()
        await db.refresh(run)
        return run
    except AggregationError as exc:
        error = str(exc)
        await _fail(db, run, error, actor, trigger, source)
        raise SyncError(error) from exc
    except Exception as exc:
        error = str(exc) or exc.__class__.__name__
        await _fail(db, run, error, actor, trigger, source)
        raise


async def _fail(
    db: AsyncSession,
    run: SyncRun,
    error: str,
    actor: str,
    trigger: str,
    source: DataSource,
) -> None:
    """Roll back the failed transaction and record a failed run + audit entry."""
    source_id = source.id
    source_name = source.name
    started_at = run.started_at
    logs = list(run.logs or [])[-MAX_LOG_LINES:]
    await db.rollback()
    try:
        failed = SyncRun(
            source_id=source_id,
            status="failed",
            trigger=trigger,
            started_at=started_at or utcnow(),
            finished_at=utcnow(),
            stats=dict(EMPTY_STATS),
            error=error,
            logs=logs,
        )
        db.add(failed)
        await db.flush()
        await append_audit(
            db,
            actor=actor,
            action="sync.run",
            entity_type="sync_run",
            entity_id=failed.id,
            details={
                "source_id": source_id,
                "source_name": source_name,
                "trigger": trigger,
                "status": "failed",
                "error": error,
            },
            ip_address=None,
        )
        await db.commit()
    except Exception:
        await db.rollback()
        logger.exception("Could not record failed sync run for source %s", source_id)


async def preview_from_bytes(
    content: bytes, filename: str, config: dict[str, Any], limit: int = 20
) -> dict[str, Any]:
    """Build a preview payload from raw file bytes."""
    parsed = DelimitedFileConfig.model_validate(config)
    return preview_file(content, filename, parsed, limit=limit)


async def list_runs(
    db: AsyncSession, source_id: int | None = None, limit: int = 50, offset: int = 0
) -> tuple[list[SyncRun], int]:
    """List sync runs, newest first."""
    query = select(SyncRun)
    count_query = select(func.count()).select_from(SyncRun)
    if source_id is not None:
        query = query.where(SyncRun.source_id == source_id)
        count_query = count_query.where(SyncRun.source_id == source_id)
    total = int(await db.scalar(count_query) or 0)
    rows = (
        (await db.execute(query.order_by(SyncRun.id.desc()).limit(limit).offset(offset)))
        .scalars()
        .all()
    )
    return list(rows), total


async def scheduler_tick(db: AsyncSession) -> int:
    """Enqueue and run due scheduled sources. Returns the number of runs started."""
    now = utcnow()
    due = (
        (
            await db.execute(
                select(DataSource).where(
                    DataSource.is_active.is_(True),
                    DataSource.sync_interval_minutes.is_not(None),
                    DataSource.next_sync_at.is_not(None),
                    DataSource.next_sync_at <= now,
                )
            )
        )
        .scalars()
        .all()
    )
    started = 0
    for source in due:
        try:
            await run_sync(db, source, trigger="schedule")
            started += 1
        except SyncError as exc:
            logger.warning("Scheduled sync for source %s skipped: %s", source.id, exc)
    if started == 0:
        await db.rollback()
    return started


async def _scheduler_loop(interval_seconds: int) -> None:
    from app.db import SessionLocal

    while True:
        try:
            async with SessionLocal() as session:
                await scheduler_tick(session)
        except asyncio.CancelledError:  # pragma: no cover - shutdown path
            raise
        except Exception as exc:  # pragma: no cover - defensive
            logger.error("Scheduler tick failed: %s", exc)
        await asyncio.sleep(max(5, interval_seconds))


def start_scheduler(interval_seconds: int) -> asyncio.Task:
    """Start the background scheduler task."""
    return asyncio.create_task(_scheduler_loop(interval_seconds))


async def due_sources(db: AsyncSession) -> list[DataSource]:
    """Return sources whose next scheduled sync is due."""
    return list(
        (
            await db.execute(
                select(DataSource).where(
                    DataSource.is_active.is_(True),
                    DataSource.sync_interval_minutes.is_not(None),
                    DataSource.next_sync_at.is_not(None),
                    DataSource.next_sync_at <= utcnow(),
                )
            )
        )
        .scalars()
        .all()
    )


async def cancel_stale_runs(db: AsyncSession, older_than_minutes: int = 60) -> int:
    """Mark long-running runs as cancelled (housekeeping for crashed workers)."""
    cutoff = utcnow() - timedelta(minutes=older_than_minutes)
    result = await db.execute(
        update(SyncRun)
        .where(SyncRun.status.in_(("pending", "running")), SyncRun.started_at < cutoff)
        .values(status="cancelled", finished_at=utcnow(), error="Run cancelled: worker stopped")
    )
    await db.commit()
    return result.rowcount or 0


def run_duration(run: SyncRun) -> float | None:
    """Duration of a run in seconds, when both timestamps are present."""
    if isinstance(run.started_at, datetime) and isinstance(run.finished_at, datetime):
        return round((run.finished_at - run.started_at).total_seconds(), 3)
    return None
