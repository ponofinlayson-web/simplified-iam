"""Dashboard endpoint: KPIs, sync activity, top entitlements, recent audit."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import ReadUser
from app.db import get_db
from app.models.access_profile import AccessProfile
from app.models.account import Account
from app.models.audit import AuditEntry
from app.models.campaign import Campaign, CampaignItem
from app.models.campaign_template import CampaignTemplate
from app.models.catalog import CatalogRole, CatalogVendor, EntitlementCatalogLink
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.models.mixins import utcnow
from app.models.risk import RiskSignal
from app.models.sod import PolicyViolation
from app.models.source import DataSource
from app.models.sync import SyncRun
from app.schemas.system import (
    CampaignHealth,
    DashboardOut,
    PrivilegedByVendor,
    SyncDayPoint,
    TopAccessProfile,
    TopEntitlement,
    UpcomingCampaign,
    UpcomingReview,
)
from app.services.catalog.queries import effective_entitlement_privileged
from app.services.policies import next_due, policy_for
from app.services.remediation import overdue_count, task_counts
from app.services.requests.queries import stats

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("", response_model=DashboardOut)
async def dashboard(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> DashboardOut:
    """Aggregated dashboard payload."""
    identities = int(await db.scalar(select(func.count()).select_from(Identity)) or 0)
    sources = int(await db.scalar(select(func.count()).select_from(DataSource)) or 0)
    accounts = int(await db.scalar(select(func.count()).select_from(Account)) or 0)
    uncorrelated = int(
        await db.scalar(
            select(func.count()).select_from(Account).where(Account.identity_id.is_(None))
        )
        or 0
    )
    entitlements = int(await db.scalar(select(func.count()).select_from(Entitlement)) or 0)
    # A privilege that rests only on a dormant catalog link (retired role, disabled vendor) is
    # unclassified at read time; the stored flag itself is kept for when the vendor returns.
    privileged = int(
        await db.scalar(
            select(func.count()).select_from(Entitlement).where(effective_entitlement_privileged())
        )
        or 0
    )

    sources_by_type: dict[str, int] = {}
    for source_type, count in (
        await db.execute(
            select(DataSource.source_type, func.count()).group_by(DataSource.source_type)
        )
    ).all():
        sources_by_type[source_type] = int(count)

    now = utcnow()
    days: list[SyncDayPoint] = []
    for offset in range(29, -1, -1):
        day = (now - timedelta(days=offset)).date()
        days.append(SyncDayPoint(date=day.isoformat()))

    since = now - timedelta(days=30)
    runs = (await db.execute(select(SyncRun).where(SyncRun.created_at >= since))).scalars().all()
    index = {point.date: point for point in days}
    for run in runs:
        created = run.created_at if isinstance(run.created_at, datetime) else None
        if not created:
            continue
        point = index.get(created.date().isoformat())
        if point is None:
            continue
        point.runs += 1
        if run.status == "success":
            point.success += 1
        elif run.status == "failed":
            point.failed += 1

    latest = (
        (await db.execute(select(SyncRun).order_by(SyncRun.id.desc()).limit(5))).scalars().all()
    )
    source_names = {
        row.id: row.name for row in (await db.execute(select(DataSource.id, DataSource.name))).all()
    }
    latest_runs = [
        {
            "id": run.id,
            "source_id": run.source_id,
            "source_name": source_names.get(run.source_id),
            "status": run.status,
            "trigger": run.trigger,
            "started_at": run.started_at.isoformat() if run.started_at else None,
            "finished_at": run.finished_at.isoformat() if run.finished_at else None,
            "stats": run.stats,
            "error": run.error,
        }
        for run in latest
    ]

    holder_rows = (
        await db.execute(
            select(Entitlement, func.count(Account.id).label("holders"))
            .join(Account.entitlements)
            .group_by(Entitlement.id)
            .order_by(func.count(Account.id).desc())
            .limit(5)
        )
    ).all()
    top_entitlements = [
        TopEntitlement(
            id=entitlement.id,
            name=entitlement.name,
            source=source_names.get(entitlement.source_id, f"#{entitlement.source_id}"),
            holders=int(holders),
            privileged=entitlement.is_privileged,
        )
        for entitlement, holders in holder_rows
    ]

    # Access profiles by holder count: one aggregate over the junction, no per-profile load.
    profile_rows = (
        await db.execute(
            select(AccessProfile, func.count(Identity.id).label("holders"))
            .join(AccessProfile.identities)
            .group_by(AccessProfile.id)
            .order_by(func.count(Identity.id).desc())
            .limit(5)
        )
    ).all()
    top_access_profiles = [
        TopAccessProfile(
            id=profile.id,
            name=profile.name,
            source=source_names.get(profile.source_id, f"#{profile.source_id}"),
            holders=int(holders),
            entitlements=len(profile.entitlements),
            is_active=profile.is_active,
        )
        for profile, holders in profile_rows
    ]

    campaign_health = await _campaign_health(db)
    request_stats = await stats(db)
    remediation_counts = await task_counts(db)
    open_remediation = int(remediation_counts.get("open", 0))
    overdue_tasks = await overdue_count(db, older_than=await _remediation_overdue_window(db))
    upcoming = await _upcoming_campaigns(db, limit=5)
    upcoming_reviews = await _upcoming_reviews(db)

    recent = (
        (await db.execute(select(AuditEntry).order_by(AuditEntry.id.desc()).limit(8)))
        .scalars()
        .all()
    )
    recent_audit = [
        {
            "id": row.id,
            "actor": row.actor,
            "action": row.action,
            "entity_type": row.entity_type,
            "entity_id": row.entity_id,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row in recent
    ]

    # Phase I: SoD / risk counts for the compliance KPI cards.
    policy_violations = await _policy_violation_counts(db)
    risk_counts = await _risk_counts(db)
    kpis: dict[str, Any] = {
        "identities": {"label": "Identities", "value": identities},
        "sources": {"label": "Sources", "value": sources},
        "accounts": {"label": "Accounts", "value": accounts},
        "uncorrelated": {"label": "Uncorrelated accounts", "value": uncorrelated},
        "entitlements": {"label": "Entitlements", "value": entitlements},
        "privileged": {"label": "Privileged entitlements", "value": privileged},
        "campaigns_due": {
            "label": "Campaigns due",
            "value": campaign_health.due_soon,
            "hint": f"{campaign_health.active} active",
        },
        "open_remediation": {
            "label": "Open remediation",
            "value": open_remediation,
            "hint": "tasks for technicians",
        },
        "overdue_tasks": {
            "label": "Overdue tasks",
            "value": overdue_tasks,
            "hint": "past the first escalation",
        },
        "open_requests": {
            "label": "Open requests",
            "value": request_stats["open"],
            "hint": f"{request_stats['pending_override']} waiting for an override",
        },
        "awaiting_fulfilment": {
            "label": "Awaiting grant",
            "value": request_stats["awaiting_fulfilment"],
            "hint": "approved, grant task open",
        },
        "policy_violations": {
            "label": "Policy violations",
            "value": policy_violations["open"],
            "hint": f"{policy_violations['high']} high severity",
        },
        "high_risk": {
            "label": "High-risk identities",
            "value": risk_counts["high"],
            "hint": f"{risk_counts['medium']} medium",
        },
    }
    return DashboardOut(
        kpis=kpis,
        sources_by_type=sources_by_type,
        sync_activity=days,
        latest_runs=latest_runs,
        top_entitlements=top_entitlements,
        top_access_profiles=top_access_profiles,
        privileged_by_vendor=await _privileged_by_vendor(db),
        campaign_health=campaign_health,
        upcoming_campaigns=upcoming,
        uncorrelated={"count": uncorrelated, "total": accounts},
        recent_audit=recent_audit,
        policy_violations=policy_violations,
        risk=risk_counts,
        upcoming_reviews=upcoming_reviews,
    )


async def _policy_violation_counts(db: AsyncSession) -> dict[str, int]:
    open_total = int(
        await db.scalar(
            select(func.count())
            .select_from(PolicyViolation)
            .where(PolicyViolation.status == "open")
        )
        or 0
    )
    high = int(
        await db.scalar(
            select(func.count())
            .select_from(PolicyViolation)
            .where(PolicyViolation.status == "open", PolicyViolation.severity == "high")
        )
        or 0
    )
    return {"open": open_total, "high": high}


async def _risk_counts(db: AsyncSession) -> dict[str, Any]:
    rows = await db.execute(select(Identity.risk_level, func.count()).group_by(Identity.risk_level))
    levels = {level: int(count) for level, count in rows.all() if level}
    active = await db.execute(select(RiskSignal.signal).where(RiskSignal.resolved_at.is_(None)))
    by_signal: dict[str, int] = {}
    for (signal,) in active.all():
        by_signal[signal] = by_signal.get(signal, 0) + 1
    return {
        "high": levels.get("high", 0),
        "medium": levels.get("medium", 0),
        "low": levels.get("low", 0),
        "by_signal": by_signal,
    }


async def _privileged_by_vendor(db: AsyncSession) -> list[PrivilegedByVendor]:
    """Privileged entitlements grouped by the vendor of their linked catalog role."""
    rows = (
        await db.execute(
            select(
                CatalogVendor.vendor, CatalogVendor.product, CatalogRole.vendor_code, func.count()
            )
            .select_from(EntitlementCatalogLink)
            .join(CatalogRole, CatalogRole.id == EntitlementCatalogLink.catalog_role_id)
            .join(CatalogVendor, CatalogVendor.code == CatalogRole.vendor_code)
            .join(Entitlement, Entitlement.id == EntitlementCatalogLink.entitlement_id)
            .where(
                effective_entitlement_privileged(),
                EntitlementCatalogLink.dismissed.is_(False),
                CatalogRole.retired_at.is_(None),
                func.coalesce(CatalogVendor.enabled, False).is_(True),
            )
            .group_by(CatalogRole.vendor_code, CatalogVendor.vendor, CatalogVendor.product)
            .order_by(func.count().desc(), CatalogVendor.vendor)
            .limit(8)
        )
    ).all()
    return [
        PrivilegedByVendor(
            vendor_code=code, vendor=vendor, product=product, privileged_count=int(count)
        )
        for vendor, product, code, count in rows
    ]


async def _remediation_overdue_window(db: AsyncSession) -> timedelta:
    """Open tasks are overdue once they pass the remediation policy's first repeat interval."""
    policy = await policy_for(db, "remediation_open")
    return next_due(utcnow(), policy.repeat_every, policy.repeat_unit) - utcnow()


async def _campaign_health(db: AsyncSession) -> CampaignHealth:
    """Aggregate campaign counts and completion across open campaigns."""
    status_counts = {
        status: int(count)
        for status, count in (
            await db.execute(select(Campaign.status, func.count()).group_by(Campaign.status))
        ).all()
    }
    decision_counts = {
        decision: int(count)
        for decision, count in (
            await db.execute(
                select(CampaignItem.decision, func.count())
                .join(Campaign, Campaign.id == CampaignItem.campaign_id)
                .where(Campaign.status == "active")
                .group_by(CampaignItem.decision)
            )
        ).all()
    }
    total = sum(decision_counts.values())
    pending = decision_counts.get("pending", 0)
    now = utcnow()
    horizon = now + timedelta(days=7)
    due_rows = (
        (await db.execute(select(Campaign.due_at).where(Campaign.status == "active")))
        .scalars()
        .all()
    )
    due_soon = 0
    overdue = 0
    for due_at in due_rows:
        if not isinstance(due_at, datetime):
            continue
        if due_at < now:
            overdue += 1
        elif due_at <= horizon:
            due_soon += 1
    return CampaignHealth(
        active=status_counts.get("active", 0),
        draft=status_counts.get("draft", 0),
        completed=status_counts.get("completed", 0),
        items_pending=pending,
        items_total=total,
        completion_percent=round(100 * (total - pending) / total, 1) if total else 0.0,
        due_soon=due_soon,
        overdue=overdue,
    )


async def _upcoming_campaigns(db: AsyncSession, limit: int = 5) -> list[UpcomingCampaign]:
    """Open campaigns ordered by due date, soonest and overdue first."""
    rows = (
        (
            await db.execute(
                select(Campaign)
                .where(Campaign.status.in_(("active", "draft")))
                .order_by(Campaign.due_at.is_(None), Campaign.due_at, Campaign.id)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    if not rows:
        return []
    reviewer_ids = {row.reviewer_identity_id for row in rows if row.reviewer_identity_id}
    reviewers = {
        row.id: (row.display_name or row.username)
        for row in (
            await db.execute(
                select(Identity.id, Identity.username, Identity.display_name).where(
                    Identity.id.in_(reviewer_ids)
                )
            )
        ).all()
    }
    pending_rows = (
        await db.execute(
            select(CampaignItem.campaign_id, CampaignItem.decision, func.count())
            .where(CampaignItem.campaign_id.in_([row.id for row in rows]))
            .group_by(CampaignItem.campaign_id, CampaignItem.decision)
        )
    ).all()
    counts: dict[int, dict[str, int]] = {}
    for campaign_id, decision, count in pending_rows:
        counts.setdefault(int(campaign_id), {})[decision] = int(count)
    upcoming = []
    for row in rows:
        per_decision = counts.get(row.id, {})
        total = sum(per_decision.values())
        pending = per_decision.get("pending", 0)
        upcoming.append(
            UpcomingCampaign(
                id=row.id,
                name=row.name,
                status=row.status,
                due_at=row.due_at,
                reviewer=reviewers.get(row.reviewer_identity_id)
                if row.reviewer_identity_id
                else None,
                pending=pending,
                completion_percent=round(100 * (total - pending) / total, 1) if total else 0.0,
            )
        )
    return upcoming


async def _upcoming_reviews(db: AsyncSession) -> list[UpcomingReview]:
    """Active templates whose next run is within the next 14 days."""
    now = utcnow()
    horizon = now + timedelta(days=14)
    rows = (
        (
            await db.execute(
                select(CampaignTemplate)
                .where(
                    CampaignTemplate.is_active.is_(True),
                    CampaignTemplate.next_run_at.is_not(None),
                    CampaignTemplate.next_run_at <= horizon,
                )
                .order_by(CampaignTemplate.next_run_at, CampaignTemplate.id)
                .limit(5)
            )
        )
        .scalars()
        .all()
    )
    return [
        UpcomingReview(
            id=row.id,
            name=row.name,
            recurrence=row.recurrence,
            next_run_at=row.next_run_at,
            reviewer_mode=row.reviewer_mode,
        )
        for row in rows
    ]
