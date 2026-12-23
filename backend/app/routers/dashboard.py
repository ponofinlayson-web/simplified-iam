"""Dashboard endpoint: KPIs, sync activity, top entitlements, recent audit."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import ReadUser
from app.db import get_db
from app.models.account import Account
from app.models.audit import AuditEntry
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.models.mixins import utcnow
from app.models.source import DataSource
from app.models.sync import SyncRun
from app.schemas.system import DashboardOut, SyncDayPoint, TopEntitlement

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
    privileged = int(
        await db.scalar(
            select(func.count()).select_from(Entitlement).where(Entitlement.is_privileged.is_(True))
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

    kpis: dict[str, Any] = {
        "identities": {"label": "Identities", "value": identities},
        "sources": {"label": "Sources", "value": sources},
        "accounts": {"label": "Accounts", "value": accounts},
        "uncorrelated": {"label": "Uncorrelated accounts", "value": uncorrelated},
        "entitlements": {"label": "Entitlements", "value": entitlements},
        "privileged": {"label": "Privileged entitlements", "value": privileged},
        "campaigns_due": {"label": "Campaigns due", "value": 0},
    }
    return DashboardOut(
        kpis=kpis,
        sources_by_type=sources_by_type,
        sync_activity=days,
        latest_runs=latest_runs,
        top_entitlements=top_entitlements,
        uncorrelated={"count": uncorrelated, "total": accounts},
        recent_audit=recent_audit,
    )
