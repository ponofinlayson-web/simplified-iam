"""Scheduled report service: on-demand exports, schedules, mail and retention (Phase J).

Files live under ``<data dir>/reports/<run id>.csv`` and are served by
``GET /api/reports/runs/{id}/download``. The sender stays text/html — report mail carries a
summary (row count + the first 10 rows as a table) and a link, never an attachment.
"""

from __future__ import annotations

import calendar
import csv
import io
import logging
from contextlib import suppress
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.settings import get_settings
from app.models.mixins import utcnow
from app.models.report import ReportRun, ScheduledReport
from app.models.user import User
from app.services.email.outbox import notify
from app.services.reports.registry import REGISTRY, report_keys

logger = logging.getLogger("simplified-iam.reports")

MAX_PREVIEW_ROWS = 10


def reports_dir() -> Path:
    """The directory report files are written to (next to the SQLite DB, else ./data)."""
    url = get_settings().database_url
    if url.startswith("sqlite") and "///" in url:
        path = url.split("///", 1)[1]
        if path and path != ":memory:":
            return Path(path).resolve().parent / "reports"
    return Path("./data").resolve() / "reports"


def render_csv(columns: list[str], rows: list[list[Any]]) -> str:
    """Render report rows as RFC 4180 CSV text (the same writer shape as campaign exports)."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(columns)
    for row in rows:
        writer.writerow(["" if value is None else value for value in row])
    return buffer.getvalue()


def _write_file(run_id: int, text: str) -> tuple[str, int]:
    directory = reports_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{run_id}.csv"
    encoded = text.encode("utf-8")
    path.write_bytes(encoded)
    return str(path), len(encoded)


def _parse_time_of_day(value: str) -> tuple[int, int]:
    hour, minute = value.split(":", 1)
    return int(hour), int(minute)


def _clamp_day(year: int, month: int, day: int) -> int:
    return min(day, calendar.monthrange(year, month)[1])


def next_run_for_schedule(
    cadence: str,
    *,
    weekday: int | None,
    day_of_month: int | None,
    time_of_day: str,
    now: datetime | None = None,
) -> datetime:
    """The next instant a schedule fires, strictly after ``now`` (UTC).

    ``weekday`` is 0=Monday..6=Sunday; ``day_of_month`` is clamped to the month's length.
    """
    moment = now or utcnow()
    hour, minute = _parse_time_of_day(time_of_day)

    def at(date: datetime) -> datetime:
        return datetime(date.year, date.month, date.day, hour, minute)

    if cadence == "daily":
        candidate = at(moment)
        if candidate <= moment:
            candidate = at(moment + timedelta(days=1))
        return candidate

    if cadence == "weekly":
        target = int(weekday) if weekday is not None else moment.weekday()
        days_ahead = (target - moment.weekday()) % 7
        candidate_date = moment + timedelta(days=days_ahead)
        candidate = at(candidate_date)
        if candidate <= moment:
            candidate = at(candidate_date + timedelta(days=7))
        return candidate

    # monthly
    target_day = int(day_of_month) if day_of_month is not None else moment.day
    day = _clamp_day(moment.year, moment.month, target_day)
    candidate = datetime(moment.year, moment.month, day, hour, minute)
    if candidate <= moment:
        year, month = moment.year, moment.month + 1
        if month > 12:
            year, month = year + 1, 1
        day = _clamp_day(year, month, target_day)
        candidate = datetime(year, month, day, hour, minute)
    return candidate


async def _execute_run(
    db: AsyncSession,
    run: ReportRun,
    schedule: ScheduledReport | None,
    moment: datetime,
) -> None:
    """Run the report body, write its CSV, update the run, and mail the schedule recipients."""
    entry = REGISTRY[run.report_key]
    columns, rows = await entry["fn"](db)
    text = render_csv(columns, rows)
    try:
        file_path, file_size = _write_file(run.id, text)
    except OSError as exc:  # pragma: no cover - filesystem full / read-only
        run.status = "failed"
        run.finished_at = moment
        run.error = f"Could not write report file: {exc}"
        await db.flush()
        return
    run.status = "completed"
    run.finished_at = moment
    run.row_count = len(rows)
    run.file_path = file_path
    run.file_size = file_size
    await db.flush()
    if schedule is not None:
        await _mail_report(db, schedule, run, columns, rows, moment)


async def _mail_report(
    db: AsyncSession,
    schedule: ScheduledReport,
    run: ReportRun,
    columns: list[str],
    rows: list[list[Any]],
    moment: datetime,
) -> None:
    """Queue one ``report_ready`` mail per recipient with an address; skip the rest."""
    from app.core.settings import get_settings as _gs

    base = (_gs().app_base_url or "http://localhost:8095").rstrip("/")
    entry = REGISTRY[run.report_key]
    context = {
        "report_name": schedule.name or entry["name"],
        "report_key": run.report_key,
        "row_count": run.row_count,
        "columns": columns,
        "rows": rows[:MAX_PREVIEW_ROWS],
        "run_id": run.id,
        "generated_at": moment.isoformat(),
        "link": f"{base}/reports",
    }
    recipients: list[Any] = []
    user_ids = list(schedule.recipient_user_ids or [])
    if user_ids:
        users = (
            (await db.execute(select(User).where(User.id.in_(user_ids), User.is_active.is_(True))))
            .scalars()
            .all()
        )
        recipients.extend(users)
    recipients.extend(str(email) for email in (schedule.extra_recipients or []))
    for recipient in recipients:
        await notify(
            db,
            recipient,
            "report_ready",
            context,
            reference_type="report_run",
            reference_id=run.id,
            dedupe_extra=f"{run.id}",
            respect_settings=False,
        )


def run_now_key(now: datetime) -> datetime:
    """A deterministic idempotency key for a manual "Run now" (one per minute)."""
    return now.replace(second=0, microsecond=0)


async def run_schedule_once(
    db: AsyncSession, schedule: ScheduledReport, *, now: datetime | None = None
) -> ReportRun:
    """Run one schedule now, idempotently per ``(schedule_id, scheduled_for)``."""
    moment = now or utcnow()
    scheduled_for = run_now_key(moment)
    existing = await db.scalar(
        select(ReportRun).where(
            ReportRun.schedule_id == schedule.id,
            ReportRun.scheduled_for == scheduled_for,
        )
    )
    if existing is not None:
        return existing
    run = ReportRun(
        report_key=schedule.report_key,
        schedule_id=schedule.id,
        requested_by=schedule.created_by,
        scheduled_for=scheduled_for,
        started_at=moment,
        status="running",
    )
    try:
        async with db.begin_nested():
            db.add(run)
            await db.flush()
    except IntegrityError:
        existing = await db.scalar(
            select(ReportRun).where(
                ReportRun.schedule_id == schedule.id,
                ReportRun.scheduled_for == scheduled_for,
            )
        )
        return existing  # type: ignore[return-value]
    await _execute_run(db, run, schedule, moment)
    await db.commit()
    await db.refresh(run)
    return run


async def on_demand_export(
    db: AsyncSession, report_key: str, *, requested_by: str | None
) -> ReportRun:
    """Create and run an on-demand export; returns the completed run."""
    moment = utcnow()
    run = ReportRun(
        report_key=report_key,
        schedule_id=None,
        requested_by=requested_by,
        scheduled_for=moment,
        started_at=moment,
        status="running",
    )
    db.add(run)
    await db.flush()
    try:
        await _execute_run(db, run, None, moment)
        await db.commit()
        await db.refresh(run)
        return run
    except Exception as exc:  # noqa: BLE001 - record the failure and re-raise
        await db.rollback()
        failed = await db.get(ReportRun, run.id)
        if failed is not None:
            failed.status = "failed"
            failed.finished_at = utcnow()
            failed.error = str(exc) or exc.__class__.__name__
            await db.commit()
        raise


async def due_reports(db: AsyncSession, *, now: datetime | None = None) -> int:
    """Run active schedules whose ``next_run_at`` is due. Returns the number started."""
    moment = now or utcnow()
    due = (
        (
            await db.execute(
                select(ScheduledReport).where(
                    ScheduledReport.is_active.is_(True),
                    ScheduledReport.next_run_at.is_not(None),
                    ScheduledReport.next_run_at <= moment,
                )
            )
        )
        .scalars()
        .all()
    )
    started = 0
    for schedule in due:
        scheduled_for = schedule.next_run_at
        if (
            await db.scalar(
                select(ReportRun.id).where(
                    ReportRun.schedule_id == schedule.id,
                    ReportRun.scheduled_for == scheduled_for,
                )
            )
        ) is not None:
            continue
        run = ReportRun(
            report_key=schedule.report_key,
            schedule_id=schedule.id,
            requested_by=schedule.created_by,
            scheduled_for=scheduled_for,
            started_at=moment,
            status="running",
        )
        try:
            # Advance the schedule and claim the slot in one savepoint, so a concurrent tick
            # that loses the insert race leaves neither an advanced schedule nor a stale run.
            async with db.begin_nested():
                schedule.last_run_at = moment
                schedule.next_run_at = next_run_for_schedule(
                    schedule.cadence,
                    weekday=schedule.weekday,
                    day_of_month=schedule.day_of_month,
                    time_of_day=schedule.time_of_day,
                    now=moment,
                )
                db.add(run)
                await db.flush()
        except IntegrityError:
            # A concurrent tick already claimed this (schedule, scheduled_for) slot.
            continue
        await _execute_run(db, run, schedule, moment)
        started += 1
    if not started:
        await db.rollback()
    else:
        await db.commit()
    return started


async def retention_sweep(db: AsyncSession, *, now: datetime | None = None) -> int:
    """Delete report runs (and their files) older than ``report_retention_days``."""
    moment = now or utcnow()
    horizon = moment - timedelta(days=get_settings().report_retention_days)
    old = (
        (
            await db.execute(
                select(ReportRun).where(
                    ReportRun.created_at < horizon,
                    ReportRun.status.in_(("completed", "failed")),
                )
            )
        )
        .scalars()
        .all()
    )
    removed = 0
    for run in old:
        if run.file_path:
            with suppress(OSError):  # pragma: no cover - the file is already gone
                Path(run.file_path).unlink(missing_ok=True)
        await db.delete(run)
        removed += 1
    if removed:
        await db.commit()
    else:
        await db.rollback()
    return removed


def registry_out() -> list[dict[str, Any]]:
    """The registry metadata for ``GET /api/reports``."""
    return [
        {
            "key": key,
            "name": REGISTRY[key]["name"],
            "description": REGISTRY[key]["description"],
        }
        for key in report_keys()
    ]


def run_out(run: ReportRun) -> dict[str, Any]:
    """Serialize a report run for the API."""
    return {
        "id": run.id,
        "report_key": run.report_key,
        "schedule_id": run.schedule_id,
        "requested_by": run.requested_by,
        "scheduled_for": run.scheduled_for.isoformat() if run.scheduled_for else None,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "status": run.status,
        "row_count": run.row_count,
        "file_size": run.file_size,
        "error": run.error,
        "created_at": run.created_at.isoformat() if run.created_at else None,
    }


def schedule_out(schedule: ScheduledReport) -> dict[str, Any]:
    """Serialize a scheduled report for the API."""
    return {
        "id": schedule.id,
        "report_key": schedule.report_key,
        "name": schedule.name,
        "cadence": schedule.cadence,
        "weekday": schedule.weekday,
        "day_of_month": schedule.day_of_month,
        "time_of_day": schedule.time_of_day,
        "recipient_user_ids": list(schedule.recipient_user_ids or []),
        "extra_recipients": list(schedule.extra_recipients or []),
        "is_active": schedule.is_active,
        "next_run_at": schedule.next_run_at.isoformat() if schedule.next_run_at else None,
        "last_run_at": schedule.last_run_at.isoformat() if schedule.last_run_at else None,
        "created_by": schedule.created_by,
        "created_at": schedule.created_at.isoformat() if schedule.created_at else None,
    }
