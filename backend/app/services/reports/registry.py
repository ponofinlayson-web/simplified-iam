"""Scheduled report registry: six built-in reports, no new runtime dependency.

Each report is a function ``(db) -> (columns, rows)`` — a list of column names and a list of
row lists. The CSV writer and the mail preview both consume this shape, so a report only ever
declares its data once.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.access_profile import AccessProfile
from app.models.account import Account
from app.models.campaign import Campaign, CampaignItem
from app.models.catalog import CatalogRole, EntitlementCatalogLink
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.models.mixins import utcnow
from app.models.requests import AccessRequest
from app.models.risk import RiskSignal
from app.models.sod import PolicyViolation, SodPolicy
from app.models.source import DataSource
from app.models.sync import SyncRun
from app.services.catalog.queries import effective_entitlement_privileged

ReportFn = Callable[[AsyncSession], tuple[list[str], list[list[Any]]]]


async def _identity_label(db: AsyncSession, ids: set[int]) -> dict[int, str]:
    if not ids:
        return {}
    rows = await db.execute(
        select(Identity.id, Identity.display_name, Identity.username).where(Identity.id.in_(ids))
    )
    return {row.id: row.display_name or row.username for row in rows}


async def _access_review_status(db: AsyncSession) -> tuple[list[str], list[list[Any]]]:
    """Open campaigns: name, reviewer, due, items, decided, pending %."""
    campaigns = (
        (
            await db.execute(
                select(Campaign)
                .where(Campaign.status.in_(("active", "draft")))
                .order_by(Campaign.due_at.is_(None), Campaign.due_at, Campaign.id)
            )
        )
        .scalars()
        .all()
    )
    columns = ["campaign", "reviewer", "due_at", "items", "decided", "pending_percent"]
    if not campaigns:
        return (columns, [])
    ids = [campaign.id for campaign in campaigns]
    reviewers = await _identity_label(
        db, {c.reviewer_identity_id for c in campaigns if c.reviewer_identity_id is not None}
    )
    counts = (
        await db.execute(
            select(CampaignItem.campaign_id, CampaignItem.decision, func.count())
            .where(CampaignItem.campaign_id.in_(ids))
            .group_by(CampaignItem.campaign_id, CampaignItem.decision)
        )
    ).all()
    per: dict[int, dict[str, int]] = {}
    for campaign_id, decision, count in counts:
        per.setdefault(int(campaign_id), {})[decision] = int(count)
    rows: list[list[Any]] = []
    for campaign in campaigns:
        decisions = per.get(campaign.id, {})
        total = sum(decisions.values())
        decided = total - decisions.get("pending", 0)
        pending_percent = round(100 * decisions.get("pending", 0) / total, 1) if total else 0.0
        rows.append(
            [
                campaign.name,
                reviewers.get(campaign.reviewer_identity_id)
                if campaign.reviewer_identity_id
                else None,
                campaign.due_at.isoformat() if campaign.due_at else None,
                total,
                decided,
                pending_percent,
            ]
        )
    return (columns, rows)


async def _violations_open(db: AsyncSession) -> tuple[list[str], list[list[Any]]]:
    """Open separation-of-duties violations with the policy and identity."""
    rows = (
        await db.execute(
            select(
                PolicyViolation,
                SodPolicy.name,
                SodPolicy.enforcement,
                Identity.display_name,
                Identity.username,
            )
            .join(SodPolicy, SodPolicy.id == PolicyViolation.policy_id)
            .outerjoin(Identity, Identity.id == PolicyViolation.identity_id)
            .where(PolicyViolation.status == "open")
            .order_by(PolicyViolation.severity.desc(), PolicyViolation.first_seen_at.desc())
        )
    ).all()
    out: list[list[Any]] = []
    for violation, policy_name, enforcement, display_name, username in rows:
        out.append(
            [
                policy_name,
                violation.severity,
                enforcement,
                display_name or username,
                violation.status,
                violation.first_seen_at.isoformat()
                if isinstance(violation.first_seen_at, datetime)
                else violation.first_seen_at,
            ]
        )
    return (["policy", "severity", "enforcement", "identity", "status", "first_seen"], out)


async def _risk_high(db: AsyncSession) -> tuple[list[str], list[list[Any]]]:
    """Identities at high/medium risk with their active signals."""
    identities = (
        (
            await db.execute(
                select(Identity)
                .where(Identity.risk_level.in_(("high", "medium")))
                .order_by(Identity.risk_score.desc(), Identity.id)
            )
        )
        .scalars()
        .all()
    )
    columns = ["identity", "username", "level", "score", "signals"]
    if not identities:
        return (columns, [])
    ids = [identity.id for identity in identities]
    signal_rows = (
        await db.execute(
            select(RiskSignal.identity_id, RiskSignal.signal).where(
                RiskSignal.identity_id.in_(ids), RiskSignal.resolved_at.is_(None)
            )
        )
    ).all()
    signals: dict[int, list[str]] = {}
    for identity_id, signal in signal_rows:
        signals.setdefault(int(identity_id), []).append(signal)
    rows = [
        [
            identity.display_name or identity.username,
            identity.username,
            identity.risk_level,
            identity.risk_score,
            ", ".join(sorted(signals.get(identity.id, []))),
        ]
        for identity in identities
    ]
    return (columns, rows)


async def _requests_30d(db: AsyncSession) -> tuple[list[str], list[list[Any]]]:
    """Access requests in the last 30 days grouped by status and profile."""
    since = utcnow() - timedelta(days=30)
    rows = (
        await db.execute(
            select(
                AccessRequest.status,
                AccessProfile.name,
                func.count(),
            )
            .join(AccessProfile, AccessProfile.id == AccessRequest.access_profile_id)
            .where(AccessRequest.created_at >= since)
            .group_by(AccessRequest.status, AccessProfile.name)
            .order_by(AccessRequest.status, AccessProfile.name)
        )
    ).all()
    out: list[list[Any]] = [
        [status, profile_name, int(count)] for status, profile_name, count in rows
    ]
    return (["status", "access_profile", "count"], out)


async def _privileged_entitlements(db: AsyncSession) -> tuple[list[str], list[list[Any]]]:
    """Privileged entitlements with their source, holder count and catalog basis."""
    rows = (
        await db.execute(
            select(
                Entitlement.id,
                Entitlement.name,
                DataSource.name,
                func.count(Account.id),
                CatalogRole.name,
                CatalogRole.privileged_basis,
            )
            .select_from(Entitlement)
            .join(DataSource, DataSource.id == Entitlement.source_id)
            .join(Account.entitlements)
            .outerjoin(
                EntitlementCatalogLink,
                and_(
                    EntitlementCatalogLink.entitlement_id == Entitlement.id,
                    EntitlementCatalogLink.dismissed.is_(False),
                ),
            )
            .outerjoin(CatalogRole, CatalogRole.id == EntitlementCatalogLink.catalog_role_id)
            .where(effective_entitlement_privileged())
            .group_by(
                Entitlement.id,
                Entitlement.name,
                DataSource.name,
                CatalogRole.name,
                CatalogRole.privileged_basis,
            )
            .order_by(func.count(Account.id).desc())
        )
    ).all()
    out: list[list[Any]] = []
    for _id, name, source_name, holders, catalog_name, basis in rows:
        out.append([name, source_name, int(holders), catalog_name, basis])
    return (["entitlement", "source", "holders", "catalog", "privileged_basis"], out)


async def _sync_health_30d(db: AsyncSession) -> tuple[list[str], list[list[Any]]]:
    """Per-source sync health over the last 30 days."""
    since = utcnow() - timedelta(days=30)
    sources = (await db.execute(select(DataSource).order_by(DataSource.id))).scalars().all()
    columns = ["source", "runs", "failures", "last_duration_seconds", "uncorrelated"]
    if not sources:
        return (columns, [])
    source_ids = [source.id for source in sources]
    run_rows = (
        await db.execute(
            select(
                SyncRun.source_id,
                func.count(),
                func.sum(case((SyncRun.status == "failed", 1), else_=0)),
            )
            .where(SyncRun.source_id.in_(source_ids), SyncRun.created_at >= since)
            .group_by(SyncRun.source_id)
        )
    ).all()
    run_stats: dict[int, tuple[int, int]] = {}
    for source_id, runs, failures in run_rows:
        run_stats[int(source_id)] = (int(runs), int(failures or 0))

    uncorrelated_rows = (
        await db.execute(
            select(Account.source_id, func.count())
            .where(Account.source_id.in_(source_ids), Account.identity_id.is_(None))
            .group_by(Account.source_id)
        )
    ).all()
    uncorrelated = {int(source_id): int(count) for source_id, count in uncorrelated_rows}

    # A recent SyncRun's stats carry the per-run duration, keyed by the connector.
    duration_rows = (
        await db.execute(
            select(SyncRun.source_id, SyncRun.stats)
            .where(SyncRun.source_id.in_(source_ids), SyncRun.created_at >= since)
            .order_by(SyncRun.id.desc())
        )
    ).all()
    duration_by_source: dict[int, float | None] = {}
    for source_id, stats in duration_rows:
        if source_id in duration_by_source:
            continue
        duration = None
        if isinstance(stats, dict):
            for key in ("duration_seconds", "duration", "elapsed_seconds", "elapsed"):
                if key in stats and isinstance(stats[key], (int, float)):
                    duration = float(stats[key])
                    break
        duration_by_source[int(source_id)] = duration

    rows: list[list[Any]] = []
    for source in sources:
        runs, failures = run_stats.get(source.id, (0, 0))
        rows.append(
            [
                source.name,
                runs,
                failures,
                duration_by_source.get(source.id),
                uncorrelated.get(source.id, 0),
            ]
        )
    return (columns, rows)


REGISTRY: dict[str, dict[str, Any]] = {
    "access_review_status": {
        "name": "Access review status",
        "description": "Open certification campaigns with progress and due dates.",
        "fn": _access_review_status,
    },
    "violations_open": {
        "name": "Open policy violations",
        "description": "Separation-of-duties violations that are still open.",
        "fn": _violations_open,
    },
    "risk_high": {
        "name": "High/medium risk identities",
        "description": "Identities at high or medium risk with their active signals.",
        "fn": _risk_high,
    },
    "requests_30d": {
        "name": "Access requests (30 days)",
        "description": "Access requests by status and access profile over the last 30 days.",
        "fn": _requests_30d,
    },
    "privileged_entitlements": {
        "name": "Privileged entitlements",
        "description": "Privileged entitlements with holders and the catalog basis.",
        "fn": _privileged_entitlements,
    },
    "sync_health_30d": {
        "name": "Sync health (30 days)",
        "description": "Per-source sync runs, failures and uncorrelated accounts.",
        "fn": _sync_health_30d,
    },
}


def report_keys() -> list[str]:
    """The built-in report keys in a stable display order."""
    return list(REGISTRY)
