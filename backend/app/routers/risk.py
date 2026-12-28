"""Risk signals, the per-identity score and the risk settings (``/api/risk…``)."""

from __future__ import annotations

import csv
import io
import json
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.core.auth import AdminUser, ReadUser
from app.db import get_db
from app.models.identity import Identity
from app.models.risk import DEFAULT_SERVICE_PATTERNS, DEFAULT_WEIGHTS, RiskSignal
from app.schemas.risk import (
    RiskEvaluateOut,
    RiskIdentityOut,
    RiskIdentitySummary,
    RiskList,
    RiskSettingsIn,
    RiskSettingsOut,
    RiskSignalOut,
    RiskSummary,
)
from app.services.risk.engine import (
    SIGNAL_DESCRIPTIONS,
    SIGNAL_LABELS,
    evaluate,
    get_settings,
    summary_counts,
)

router = APIRouter(prefix="/api/risk", tags=["risk"])

EXPORT_COLUMNS = [
    "identity_id",
    "identity",
    "username",
    "email",
    "department",
    "risk_score",
    "risk_level",
    "signals",
]


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    return (
        forwarded.split(",")[0].strip()
        if forwarded
        else (request.client.host if request.client else "unknown")
    )


def _summary(identity: Identity) -> RiskIdentitySummary:
    return RiskIdentitySummary(
        id=identity.id,
        username=identity.username,
        display_name=identity.display_name,
        email=identity.email,
        department=identity.department,
        lifecycle_state=identity.lifecycle_state,
        account_type=identity.account_type or "person",
    )


def _signal_out(row: RiskSignal) -> RiskSignalOut:
    return RiskSignalOut(
        signal=row.signal,
        label=SIGNAL_LABELS.get(row.signal, row.signal),
        description=SIGNAL_DESCRIPTIONS.get(row.signal),
        severity=row.severity,
        score=row.score,
        details=row.details or {},
        first_seen_at=row.first_seen_at,
        last_seen_at=row.last_seen_at,
        resolved_at=row.resolved_at,
    )


async def _rows_for(db: AsyncSession, identities: list[Identity]) -> list[RiskIdentityOut]:
    if not identities:
        return []
    ids = [identity.id for identity in identities]
    rows = await db.execute(
        select(RiskSignal)
        .where(RiskSignal.identity_id.in_(ids), RiskSignal.resolved_at.is_(None))
        .order_by(RiskSignal.score.desc())
    )
    by_identity: dict[int, list[RiskSignal]] = {}
    for row in rows.scalars().all():
        by_identity.setdefault(int(row.identity_id), []).append(row)
    return [
        RiskIdentityOut(
            **_summary(identity).model_dump(),
            risk_score=int(identity.risk_score or 0),
            risk_level=identity.risk_level or "none",
            risk_evaluated_at=identity.risk_evaluated_at,
            signals=[_signal_out(row) for row in by_identity.get(identity.id, [])],
        )
        for identity in identities
    ]


def _filtered(
    *,
    level: str | None = None,
    signal: str | None = None,
    department: str | None = None,
    min_score: int | None = None,
    q: str | None = None,
):
    filters = []
    if level:
        filters.append(Identity.risk_level == level)
    if department:
        filters.append(Identity.department == department)
    if min_score is not None:
        filters.append(Identity.risk_score >= min_score)
    if q:
        like = f"%{q.strip()}%"
        filters.append(
            or_(
                Identity.username.ilike(like),
                Identity.display_name.ilike(like),
                Identity.email.ilike(like),
            )
        )
    if signal:
        filters.append(
            Identity.id.in_(
                select(RiskSignal.identity_id).where(
                    RiskSignal.signal == signal, RiskSignal.resolved_at.is_(None)
                )
            )
        )
    return filters


@router.get("", response_model=RiskList)
async def list_risk(
    db: Annotated[AsyncSession, Depends(get_db)],
    user: ReadUser,
    level: str | None = None,
    signal: str | None = None,
    department: str | None = None,
    min_score: int | None = None,
    q: str | None = None,
    limit: int = Query(200, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> RiskList:
    filters = _filtered(level=level, signal=signal, department=department, min_score=min_score, q=q)
    base = select(Identity).where(*filters) if filters else select(Identity)
    total = int(await db.scalar(select(func.count()).select_from(base.subquery())) or 0)
    identities = (
        (
            await db.execute(
                base.order_by(Identity.risk_score.desc(), Identity.username.asc())
                .limit(limit)
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )
    return RiskList(items=await _rows_for(db, list(identities)), total=total)


@router.get("/summary", response_model=RiskSummary)
async def risk_summary(
    db: Annotated[AsyncSession, Depends(get_db)],
    user: ReadUser,
) -> RiskSummary:
    counts = await summary_counts(db)
    return RiskSummary(
        high=counts["high"],
        medium=counts["medium"],
        low=counts["low"],
        by_signal=counts["by_signal"],
        labels=SIGNAL_LABELS,
    )


def _settings_out(settings) -> RiskSettingsOut:
    out = RiskSettingsOut.model_validate(settings)
    out.default_weights = dict(DEFAULT_WEIGHTS)
    out.default_patterns = list(DEFAULT_SERVICE_PATTERNS)
    out.default_thresholds = {
        "medium": int(settings.medium_threshold),
        "high": int(settings.high_threshold),
        "dormant_after_days": int(settings.dormant_after_days),
        "privileged_count_threshold": int(settings.privileged_count_threshold),
    }
    out.signal_labels = dict(SIGNAL_LABELS)
    return out


@router.get("/settings", response_model=RiskSettingsOut)
async def get_risk_settings(
    db: Annotated[AsyncSession, Depends(get_db)],
    user: ReadUser,
) -> RiskSettingsOut:
    return _settings_out(await get_settings(db))


@router.put("/settings", response_model=RiskSettingsOut)
async def update_risk_settings(
    payload: RiskSettingsIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> RiskSettingsOut:
    if payload.high_threshold <= payload.medium_threshold:
        raise HTTPException(
            status_code=400, detail="The high threshold must be above the medium threshold"
        )
    settings = await get_settings(db)
    changes = payload.model_dump(exclude_unset=True)
    for key, value in changes.items():
        setattr(settings, key, value)
    settings.updated_by = admin.username
    settings.updated_at = func.now()
    await db.flush()
    # Decision: a settings change re-runs the evaluation for every identity on save, so the
    # list the administrator returns to already reflects the new thresholds.
    outcome = await evaluate(db)
    await append_audit(
        db,
        actor=admin.username,
        action="risk.settings.update",
        entity_type="risk_settings",
        entity_id=1,
        details={"fields": sorted(changes), "reevaluated": outcome.evaluated},
        ip_address=_client_ip(request),
    )
    await db.commit()
    await db.refresh(settings)
    return _settings_out(settings)


@router.post("/evaluate", response_model=RiskEvaluateOut)
async def evaluate_risk(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
    identity_id: int | None = None,
) -> RiskEvaluateOut:
    outcome = await evaluate(db, identity_ids={identity_id} if identity_id is not None else None)
    await append_audit(
        db,
        actor=admin.username,
        action="risk.evaluate",
        entity_type="identity",
        entity_id=identity_id or 0,
        details={
            "evaluated": outcome.evaluated,
            "opened": outcome.opened,
            "updated": outcome.updated,
            "resolved": outcome.resolved,
        },
        ip_address=_client_ip(request),
    )
    await db.commit()
    return RiskEvaluateOut(
        identities_evaluated=outcome.evaluated,
        signals_opened=outcome.opened,
        signals_updated=outcome.updated,
        signals_resolved=outcome.resolved,
    )


@router.get("/export.csv")
async def export_risk(
    db: Annotated[AsyncSession, Depends(get_db)],
    user: ReadUser,
    level: str | None = None,
    signal: str | None = None,
    department: str | None = None,
    min_score: int | None = None,
    q: str | None = None,
) -> StreamingResponse:
    filters = _filtered(level=level, signal=signal, department=department, min_score=min_score, q=q)
    base = select(Identity).where(*filters) if filters else select(Identity)
    identities = (
        (await db.execute(base.order_by(Identity.risk_score.desc(), Identity.username.asc())))
        .scalars()
        .all()
    )
    rows = await _rows_for(db, list(identities))
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(EXPORT_COLUMNS)
    for item in rows:
        writer.writerow(
            [
                item.id,
                item.display_name,
                item.username,
                item.email,
                item.department,
                item.risk_score,
                item.risk_level,
                json.dumps(
                    [
                        {"signal": s.signal, "severity": s.severity, "score": s.score}
                        for s in item.signals
                    ]
                ),
            ]
        )
    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="risk.csv"'},
    )
