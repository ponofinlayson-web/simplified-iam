"""Scheduled report endpoints: registry, on-demand export, schedules, run history, download."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.core.auth import AdminUser, ReadUser
from app.db import get_db
from app.models.report import ReportRun, ScheduledReport
from app.schemas.report import (
    ReportRegistryItem,
    ReportRunList,
    ReportRunOut,
    ReportScheduleIn,
    ReportScheduleList,
    ReportScheduleOut,
)
from app.services.reports import service
from app.services.reports.registry import REGISTRY

router = APIRouter(prefix="/api/reports", tags=["reports"])


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    return (
        forwarded.split(",")[0].strip()
        if forwarded
        else (request.client.host if request.client else "unknown")
    )


def _require_report_key(report_key: str) -> None:
    if report_key not in REGISTRY:
        raise HTTPException(status_code=404, detail=f"Unknown report {report_key!r}")


async def _audit(
    db: AsyncSession,
    request: Request,
    admin: AdminUser,
    action: str,
    entity_type: str,
    entity_id: str,
    **details: object,
) -> None:
    await append_audit(
        db,
        actor=admin.username,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details,
        ip_address=_client_ip(request),
    )


@router.get("", response_model=list[ReportRegistryItem])
async def list_reports(_: ReadUser) -> list[ReportRegistryItem]:
    """The built-in reports available to schedule or export."""
    return [
        ReportRegistryItem(key=item["key"], name=item["name"], description=item["description"])
        for item in service.registry_out()
    ]


@router.post("/{report_key}/export", response_model=ReportRunOut)
async def export_report(
    report_key: str,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> ReportRunOut:
    """Run a report on demand and return its download metadata."""
    _require_report_key(report_key)
    run = await service.on_demand_export(db, report_key, requested_by=admin.username)
    await _audit(
        db,
        request,
        admin,
        "report.export",
        "report_run",
        str(run.id),
        report_key=report_key,
        row_count=run.row_count,
    )
    await db.commit()
    return ReportRunOut(**service.run_out(run))


@router.get("/runs", response_model=ReportRunList)
async def list_runs(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
    report_key: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> ReportRunList:
    """Recent report runs, optionally filtered by report key."""
    query = select(ReportRun)
    count_query = select(func.count()).select_from(ReportRun)
    if report_key:
        query = query.where(ReportRun.report_key == report_key)
        count_query = count_query.where(ReportRun.report_key == report_key)
    total = int(await db.scalar(count_query) or 0)
    rows = (
        (await db.execute(query.order_by(ReportRun.id.desc()).limit(limit).offset(offset)))
        .scalars()
        .all()
    )
    return ReportRunList(items=[ReportRunOut(**service.run_out(run)) for run in rows], total=total)


@router.get("/runs/{run_id}", response_model=ReportRunOut)
async def get_run(
    run_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> ReportRunOut:
    """Metadata for one report run."""
    run = await db.get(ReportRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Report run not found")
    return ReportRunOut(**service.run_out(run))


@router.get("/runs/{run_id}/download")
async def download_run(
    run_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> FileResponse:
    """Serve the CSV for a completed report run."""
    run = await db.get(ReportRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Report run not found")
    if not run.file_path or run.status != "completed":
        raise HTTPException(status_code=409, detail="Report run has no downloadable file")
    path = Path(run.file_path)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Report file is no longer available")
    filename = f"{run.report_key}-{run.id}.csv"
    return FileResponse(
        path,
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@router.get("/schedules", response_model=ReportScheduleList)
async def list_schedules(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> ReportScheduleList:
    """Scheduled reports."""
    rows = (await db.execute(select(ScheduledReport).order_by(ScheduledReport.id))).scalars().all()
    return ReportScheduleList(
        items=[ReportScheduleOut(**service.schedule_out(row)) for row in rows],
        total=len(rows),
    )


@router.post("/schedules", response_model=ReportScheduleOut, status_code=201)
async def create_schedule(
    payload: ReportScheduleIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> ReportScheduleOut:
    """Create a scheduled report."""
    _require_report_key(payload.report_key)
    from app.models.mixins import utcnow

    schedule = ScheduledReport(
        report_key=payload.report_key,
        name=payload.name,
        cadence=payload.cadence,
        weekday=payload.weekday,
        day_of_month=payload.day_of_month,
        time_of_day=payload.time_of_day,
        recipient_user_ids=list(payload.recipient_user_ids),
        extra_recipients=list(payload.extra_recipients),
        is_active=payload.is_active,
        created_by=admin.username,
    )
    schedule.next_run_at = service.next_run_for_schedule(
        schedule.cadence,
        weekday=schedule.weekday,
        day_of_month=schedule.day_of_month,
        time_of_day=schedule.time_of_day,
        now=utcnow(),
    )
    db.add(schedule)
    await db.flush()
    await _audit(
        db,
        request,
        admin,
        "report.schedule_create",
        "scheduled_report",
        str(schedule.id),
        report_key=schedule.report_key,
    )
    await db.commit()
    await db.refresh(schedule)
    return ReportScheduleOut(**service.schedule_out(schedule))


@router.get("/schedules/{schedule_id}", response_model=ReportScheduleOut)
async def get_schedule(
    schedule_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> ReportScheduleOut:
    """One scheduled report."""
    schedule = await db.get(ScheduledReport, schedule_id)
    if schedule is None:
        raise HTTPException(status_code=404, detail="Schedule not found")
    return ReportScheduleOut(**service.schedule_out(schedule))


@router.put("/schedules/{schedule_id}", response_model=ReportScheduleOut)
async def update_schedule(
    schedule_id: int,
    payload: ReportScheduleIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> ReportScheduleOut:
    """Update a scheduled report (the next run is recomputed)."""
    _require_report_key(payload.report_key)
    schedule = await db.get(ScheduledReport, schedule_id)
    if schedule is None:
        raise HTTPException(status_code=404, detail="Schedule not found")
    schedule.report_key = payload.report_key
    schedule.name = payload.name
    schedule.cadence = payload.cadence
    schedule.weekday = payload.weekday
    schedule.day_of_month = payload.day_of_month
    schedule.time_of_day = payload.time_of_day
    schedule.recipient_user_ids = list(payload.recipient_user_ids)
    schedule.extra_recipients = list(payload.extra_recipients)
    schedule.is_active = payload.is_active
    from app.models.mixins import utcnow

    schedule.next_run_at = service.next_run_for_schedule(
        schedule.cadence,
        weekday=schedule.weekday,
        day_of_month=schedule.day_of_month,
        time_of_day=schedule.time_of_day,
        now=utcnow(),
    )
    await db.flush()
    await _audit(
        db,
        request,
        admin,
        "report.schedule_update",
        "scheduled_report",
        str(schedule.id),
        report_key=schedule.report_key,
    )
    await db.commit()
    await db.refresh(schedule)
    return ReportScheduleOut(**service.schedule_out(schedule))


@router.delete("/schedules/{schedule_id}", status_code=204)
async def delete_schedule(
    schedule_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> None:
    """Delete a scheduled report (past runs are kept)."""
    schedule = await db.get(ScheduledReport, schedule_id)
    if schedule is None:
        raise HTTPException(status_code=404, detail="Schedule not found")
    await _audit(
        db,
        request,
        admin,
        "report.schedule_delete",
        "scheduled_report",
        str(schedule.id),
        report_key=schedule.report_key,
    )
    await db.delete(schedule)
    await db.commit()


@router.post("/schedules/{schedule_id}/run", response_model=ReportRunOut)
async def run_schedule_now(
    schedule_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> ReportRunOut:
    """Run a schedule once, now (idempotent per ``scheduled_for``)."""
    schedule = await db.get(ScheduledReport, schedule_id)
    if schedule is None:
        raise HTTPException(status_code=404, detail="Schedule not found")
    run = await service.run_schedule_once(db, schedule)
    await _audit(
        db,
        request,
        admin,
        "report.schedule_run",
        "report_run",
        str(run.id),
        report_key=schedule.report_key,
    )
    await db.commit()
    return ReportRunOut(**service.run_out(run))
