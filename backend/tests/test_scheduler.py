"""Scheduler leases: compare-and-set acquisition, expiry and stats (Phase J)."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.scheduler import (
    JOB_NAMES,
    acquire_lease,
    job_stats,
    lease_holders,
    renew_lease,
)


async def test_job_registry_has_the_thirteen_jobs() -> None:
    assert JOB_NAMES == (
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


async def test_lease_compare_and_set(db: AsyncSession) -> None:
    assert await acquire_lease(db, "sync_due", "holder-a", 60) is True
    # A second holder cannot steal a live lease.
    assert await acquire_lease(db, "sync_due", "holder-b", 60) is False
    holders = await lease_holders(db)
    assert holders["sync_due"] == "holder-a"
    # Renewing from a different holder does not move it.
    await renew_lease(db, "sync_due", "holder-b", 60)
    holders = await lease_holders(db)
    assert holders["sync_due"] == "holder-a"


async def test_lease_same_holder_runs_every_tick(db: AsyncSession) -> None:
    """The current holder re-acquires its own lease each tick (regression: the email pump must
    run every tick, not only after the lease lapses and slows delivery 2-3x)."""
    assert await acquire_lease(db, "email_pump", "holder-a", 60) is True
    # Same holder on the next tick: still allowed (renews the lease).
    assert await acquire_lease(db, "email_pump", "holder-a", 60) is True
    # A different holder is still refused while the lease is live.
    assert await acquire_lease(db, "email_pump", "holder-b", 60) is False
    holders = await lease_holders(db)
    assert holders["email_pump"] == "holder-a"


async def test_lease_expiry_allows_a_new_holder(db: AsyncSession) -> None:
    assert await acquire_lease(db, "email_pump", "holder-a", ttl_seconds=-1) is True
    # The lease is already expired, so the next holder can claim it.
    assert await acquire_lease(db, "email_pump", "holder-b", 60) is True
    holders = await lease_holders(db)
    assert holders["email_pump"] == "holder-b"


async def test_job_stats_shape() -> None:
    stats = job_stats()
    assert set(stats) == set(JOB_NAMES)
    for name in JOB_NAMES:
        assert set(stats[name]) == {"last_run_at", "duration", "last_error"}
