"""The one scheduler: a registry of named jobs, each leased so a second process is harmless.

The background loop runs each job in its own session with its own try/except and timing line, so
one failing job never stops the others. A lease (``scheduler_leases``) is acquired per job with a
compare-and-set before it runs and renewed on completion; a process that does not hold the lease
skips the job. Row-level claims (the sync claim, the outbox CAS claim, the unique
``scheduled_for`` keys) stay where they are — the lease only prevents duplicate *ticks*.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
from collections.abc import Callable
from datetime import timedelta
from time import monotonic
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.settings import get_settings
from app.models.mixins import utcnow
from app.models.scheduler import SchedulerLease

logger = logging.getLogger("simplified-iam.scheduler")

JOB_NAMES = (
    "sync_due",
    "notification_scan",
    "email_pump",
    "templates_due",
    "reports_due",
    "cancel_stale_runs",
    "report_retention",
    "automation_rules",
    "time_bound_access",
    "webhooks_pump",
    "syslog_export",
    "itsm_sync",
    "ingestion_pull",
)

# The subset of jobs the pre-Phase-J ``scheduler_tick`` used to run on one session. The new
# jobs (templates/reports/retention/stale-runs) run only in the background loop, each in its own
# session, so they never roll back a caller's shared session.
LEGACY_TICK_JOBS = ("sync_due", "notification_scan", "email_pump")

Job = Callable[[AsyncSession], Any]

# Process-stable holder: a job re-acquires its own lease every tick so it runs at the
# configured interval. A fresh random holder per run would be refused its own unexpired
# lease and skip every tick until the lease lapsed (email pump ran ~2-3x the interval).
_HOLDER = secrets.token_hex(16)

# Process-local run stats for the settings API (last run / duration / last error).
_STATS: dict[str, dict[str, Any]] = {
    name: {"last_run_at": None, "duration": None, "last_error": None} for name in JOB_NAMES
}


async def _job_sync_due(db: AsyncSession) -> int:
    from app.services.sync_service import run_due_sources

    return await run_due_sources(db)


async def _job_email_pump(db: AsyncSession) -> dict[str, int]:
    from app.services.email.outbox import pump_with_lock

    return await pump_with_lock(db)


async def _job_notification_scan(db: AsyncSession) -> dict[str, int]:
    from app.services.email.notifications import scan_campaigns, sweep_completed_campaigns
    from app.services.policies import notification_scan

    await scan_campaigns(db)
    await sweep_completed_campaigns(db)
    # Phase H: apply the notification policies (repeats, stop, escalate, in-app rows).
    await notification_scan(db)
    await db.commit()
    return {}


async def _job_templates_due(db: AsyncSession) -> int:
    from app.services.campaign_templates import due_templates

    return await due_templates(db)


async def _job_reports_due(db: AsyncSession) -> int:
    from app.services.reports.service import due_reports

    return await due_reports(db)


async def _job_cancel_stale_runs(db: AsyncSession) -> int:
    from app.services.sync_service import cancel_stale_runs

    return await cancel_stale_runs(db)


async def _job_report_retention(db: AsyncSession) -> int:
    from app.services.reports.service import retention_sweep

    return await retention_sweep(db)


async def _job_automation_rules(db: AsyncSession) -> dict[str, int]:
    from app.services.automation import evaluate_pending

    return await evaluate_pending(db)


async def _job_time_bound_access(db: AsyncSession) -> dict[str, int]:
    from app.services.time_bound import sweep_time_bound

    return await sweep_time_bound(db)


async def _job_webhooks_pump(db: AsyncSession) -> dict[str, int]:
    from app.services.webhooks import pump

    return await pump(db)


async def _job_syslog_export(db: AsyncSession) -> dict[str, Any]:
    from app.services.syslog_export import export_batch

    return await export_batch(db)


async def _job_itsm_sync(db: AsyncSession) -> dict[str, int]:
    from app.services.itsm import pump

    return await pump(db)


async def _job_ingestion_pull(db: AsyncSession) -> dict[str, int]:
    """Pull every enabled connector whose interval is due (one transaction per connector)."""
    from app.db import SessionLocal
    from app.models.integrations import IngestionConnector
    from app.services.ingestion import pull_connector

    pulled = 0
    async with SessionLocal() as session:
        connectors = (
            (
                await session.execute(
                    select(IngestionConnector).where(IngestionConnector.enabled.is_(True))
                )
            )
            .scalars()
            .all()
        )
    for connector in connectors:
        now = utcnow()
        last = connector.last_pulled_at
        interval = max(5, int(connector.interval_minutes or 15))
        if last is not None and (now - last).total_seconds() < interval * 60:
            continue
        async with SessionLocal() as session:
            row = await session.get(IngestionConnector, connector.id)
            if row is not None:
                await pull_connector(session, row)
                pulled += 1
    return {"pulled": pulled}


JOBS: dict[str, Job] = {
    "sync_due": _job_sync_due,
    "email_pump": _job_email_pump,
    "notification_scan": _job_notification_scan,
    "templates_due": _job_templates_due,
    "reports_due": _job_reports_due,
    "cancel_stale_runs": _job_cancel_stale_runs,
    "report_retention": _job_report_retention,
    "automation_rules": _job_automation_rules,
    "time_bound_access": _job_time_bound_access,
    "webhooks_pump": _job_webhooks_pump,
    "syslog_export": _job_syslog_export,
    "itsm_sync": _job_itsm_sync,
    "ingestion_pull": _job_ingestion_pull,
}


async def acquire_lease(db: AsyncSession, name: str, holder: str, ttl_seconds: int) -> bool:
    """Claim a job lease with a compare-and-set; False when another holder owns it."""
    now = utcnow()
    expires = now + timedelta(seconds=ttl_seconds)
    row = await db.get(SchedulerLease, name)
    if row is None:
        db.add(SchedulerLease(name=name, holder=holder, acquired_at=now, expires_at=expires))
        await db.commit()
        return True
    if row.holder == holder:
        # The current holder re-acquires (renews) its own lease each tick, so a job runs at the
        # configured interval. A different holder is still refused while the lease is live.
        row.acquired_at = now
        row.expires_at = expires
        await db.commit()
        return True
    if row.expires_at is None or row.expires_at < now:
        row.holder = holder
        row.acquired_at = now
        row.expires_at = expires
        await db.commit()
        return True
    return False


async def renew_lease(db: AsyncSession, name: str, holder: str, ttl_seconds: int) -> None:
    """Extend the lease (kept by the same holder on completion so ownership is sticky)."""
    row = await db.get(SchedulerLease, name)
    if row is not None and row.holder == holder:
        row.acquired_at = utcnow()
        row.expires_at = utcnow() + timedelta(seconds=ttl_seconds)
        await db.commit()


async def lease_holders(db: AsyncSession) -> dict[str, str | None]:
    rows = (await db.execute(select(SchedulerLease))).scalars().all()
    return {row.name: row.holder for row in rows}


def job_stats() -> dict[str, dict[str, Any]]:
    """A copy of the process-local run stats (safe for serialisation)."""
    return {name: dict(value) for name, value in _STATS.items()}


def _enabled_jobs() -> list[str]:
    configured = get_settings().scheduler_jobs
    if not configured:
        return list(JOB_NAMES)
    return [name for name in JOB_NAMES if name in configured]


async def _run_job_once(name: str, tick_seconds: int) -> None:
    """Run one leased job in its own session, recording timing and any error."""
    from app.db import SessionLocal

    holder = _HOLDER
    started = monotonic()
    error: str | None = None
    try:
        async with SessionLocal() as db:
            if not await acquire_lease(db, name, holder, tick_seconds * 2):
                return
            try:
                await JOBS[name](db)
            except Exception as exc:  # noqa: BLE001 - one failing job never stops the others
                error = str(exc) or exc.__class__.__name__
                logger.warning("Scheduler job %s failed: %s", name, error)
                await db.rollback()
            await renew_lease(db, name, holder, tick_seconds * 2)
    except Exception as exc:  # noqa: BLE001 - the session itself failed to open
        error = str(exc) or exc.__class__.__name__
        logger.warning("Scheduler job %s could not run: %s", name, error)
    finally:
        _STATS[name]["last_run_at"] = utcnow().isoformat()
        _STATS[name]["duration"] = round(monotonic() - started, 4)
        _STATS[name]["last_error"] = error


async def run_jobs_on_session(db: AsyncSession) -> int:
    """Run the legacy tick jobs on an existing session (the thin-wrapper/test path).

    This replicates the pre-Phase-J ``scheduler_tick`` (due sources + campaign mail scan + outbox
    pump) and returns the number of sync runs started. The remaining jobs — templates, reports,
    retention and stale-run cancellation — run in the background loop, each in its own session, so
    their "nothing due" rollbacks never expire a caller's objects.
    """
    started = 0
    enabled = _enabled_jobs()
    for name in LEGACY_TICK_JOBS:
        if name not in enabled:
            continue
        result = await JOBS[name](db)
        if name == "sync_due" and isinstance(result, int):
            started = result
    return started


async def scheduler_tick(db: AsyncSession) -> int:
    """Run the registry jobs on the given session (kept for callers that pass a session)."""
    return await run_jobs_on_session(db)


async def _scheduler_loop(interval_seconds: int) -> None:
    while True:
        for name in _enabled_jobs():
            await _run_job_once(name, interval_seconds)
        _touch_heartbeat()
        await asyncio.sleep(max(5, interval_seconds))


def _touch_heartbeat() -> None:
    """Update the liveness file the compose worker healthcheck watches (best-effort).

    The worker serves no HTTP, so the image's default 8095 healthcheck cannot prove it is alive;
    the loop writes a timestamp here after each tick and the worker overlay's healthcheck asserts
    the file is fresh. A missing or stale file means the loop has stopped (hung or crashed).
    """
    path = get_settings().data_dir / "scheduler.ping"
    try:
        path.write_text(utcnow().isoformat(), encoding="utf-8")
    except OSError:
        logger.warning("scheduler heartbeat write failed: %s", path, exc_info=True)


def start_scheduler(interval_seconds: int) -> asyncio.Task:
    """Start the background scheduler task."""
    return asyncio.create_task(_scheduler_loop(interval_seconds))
