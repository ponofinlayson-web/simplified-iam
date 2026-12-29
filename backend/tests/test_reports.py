"""Scheduled reports: registry, on-demand export, download, schedules, retention (Phase J)."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.email import EmailMessage
from app.models.mixins import utcnow
from app.models.report import ReportRun, ScheduledReport
from app.services.reports import service
from app.services.reports.registry import report_keys


@pytest.fixture
def report_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "reports"
    monkeypatch.setattr(service, "reports_dir", lambda: directory)
    return directory


async def test_registry_has_six_built_in_reports() -> None:
    keys = report_keys()
    assert len(keys) == 6
    assert keys == [
        "access_review_status",
        "violations_open",
        "risk_high",
        "requests_30d",
        "privileged_entitlements",
        "sync_health_30d",
    ]


async def test_on_demand_export_writes_a_downloadable_csv(admin_client, report_dir: Path) -> None:
    response = await admin_client.post("/api/reports/access_review_status/export")
    assert response.status_code == 200, response.text
    run = response.json()
    assert run["status"] == "completed"
    assert run["report_key"] == "access_review_status"
    assert set(run) == {
        "id",
        "report_key",
        "schedule_id",
        "requested_by",
        "scheduled_for",
        "started_at",
        "finished_at",
        "status",
        "row_count",
        "file_size",
        "error",
        "created_at",
    }
    csv_file = report_dir / f"{run['id']}.csv"
    assert csv_file.is_file()

    download = await admin_client.get(f"/api/reports/runs/{run['id']}/download")
    assert download.status_code == 200
    assert download.headers["content-type"].startswith("text/csv")
    assert "campaign" in download.text  # the header row


async def test_schedule_create_computes_the_next_run(admin_client) -> None:
    payload = {
        "report_key": "risk_high",
        "name": "Weekly risk digest",
        "cadence": "weekly",
        "weekday": 0,
        "time_of_day": "09:30",
        "extra_recipients": ["risk@example.com"],
    }
    response = await admin_client.post("/api/reports/schedules", json=payload)
    assert response.status_code == 201, response.text
    schedule = response.json()
    assert schedule["cadence"] == "weekly"
    assert schedule["weekday"] == 0
    assert schedule["next_run_at"] is not None
    assert schedule["extra_recipients"] == ["risk@example.com"]
    # Contract key set: the Reports page renders these fields directly.
    assert set(schedule) == {
        "id",
        "report_key",
        "name",
        "cadence",
        "weekday",
        "day_of_month",
        "time_of_day",
        "recipient_user_ids",
        "extra_recipients",
        "is_active",
        "next_run_at",
        "last_run_at",
        "created_by",
        "created_at",
    }


async def test_schedule_requires_weekly_weekday(admin_client) -> None:
    response = await admin_client.post(
        "/api/reports/schedules",
        json={"report_key": "risk_high", "name": "Bad", "cadence": "weekly"},
    )
    assert response.status_code == 422


async def test_due_reports_runs_a_schedule_and_queues_mail(
    db: AsyncSession, report_dir: Path
) -> None:
    schedule = ScheduledReport(
        report_key="violations_open",
        name="Daily violations",
        cadence="daily",
        time_of_day="08:00",
        extra_recipients=["violations@example.com"],
        next_run_at=utcnow() - timedelta(minutes=1),
    )
    db.add(schedule)
    await db.commit()

    started = await service.due_reports(db)
    await db.commit()

    assert started == 1
    await db.refresh(schedule)
    assert schedule.last_run_at is not None
    assert schedule.next_run_at > utcnow() - timedelta(minutes=1)
    run = (
        (await db.execute(select(ReportRun).where(ReportRun.schedule_id == schedule.id)))
        .scalars()
        .first()
    )
    assert run is not None
    assert run.status == "completed"
    assert (report_dir / f"{run.id}.csv").is_file()
    mail = (
        (await db.execute(select(EmailMessage).where(EmailMessage.template_key == "report_ready")))
        .scalars()
        .first()
    )
    assert mail is not None
    assert mail.to == ["violations@example.com"]
    assert mail.reference_type == "report_run"
    assert mail.reference_id == str(run.id)


async def test_run_schedule_once_is_idempotent_per_scheduled_for(
    db: AsyncSession, report_dir: Path
) -> None:
    schedule = ScheduledReport(
        report_key="sync_health_30d",
        name="Sync health",
        cadence="daily",
        time_of_day="08:00",
        next_run_at=utcnow() + timedelta(days=1),
    )
    db.add(schedule)
    await db.commit()

    first = await service.run_schedule_once(db, schedule)
    second = await service.run_schedule_once(db, schedule)
    await db.commit()

    assert first.id == second.id
    runs = (
        (await db.execute(select(ReportRun).where(ReportRun.schedule_id == schedule.id)))
        .scalars()
        .all()
    )
    assert len(runs) == 1


async def test_retention_sweep_deletes_old_runs(db: AsyncSession, report_dir: Path) -> None:
    old = ReportRun(
        report_key="risk_high",
        scheduled_for=utcnow() - timedelta(days=120),
        status="completed",
        row_count=1,
        file_path=str(report_dir / "old.csv"),
    )
    old.created_at = utcnow() - timedelta(days=120)
    fresh = ReportRun(
        report_key="risk_high",
        scheduled_for=utcnow(),
        status="completed",
        row_count=1,
    )
    fresh.created_at = utcnow()
    db.add_all([old, fresh])
    await db.commit()
    report_dir.mkdir(parents=True, exist_ok=True)
    (report_dir / "old.csv").write_text("a,b\n", encoding="utf-8")

    removed = await service.retention_sweep(db)
    await db.commit()

    assert removed == 1
    remaining = (await db.execute(select(ReportRun.id))).scalars().all()
    assert remaining == [fresh.id]


async def test_reports_rbac_auditor_is_read_only(auditor_client) -> None:
    assert (await auditor_client.get("/api/reports")).status_code == 200
    assert (await auditor_client.get("/api/reports/runs")).status_code == 200
    assert (await auditor_client.get("/api/reports/schedules")).status_code == 200
    assert (await auditor_client.post("/api/reports/risk_high/export")).status_code == 403
    assert (
        await auditor_client.post(
            "/api/reports/schedules",
            json={"report_key": "risk_high", "name": "x", "cadence": "daily"},
        )
    ).status_code == 403
