"""Where SoD / risk evaluation is triggered from (Phase I).

Every trigger goes through ``after_access_change`` so the two evaluations (SoD policies,
risk signals) always run together and never fail their caller: a sync that aggregated 1,000
accounts must not be marked failed because a policy evaluation raised. The callers own the
commit and the audit entry.

Triggers: sync end (``sync_service.run_sync``), a policy change (``routers/sod``), a manual
access-profile assignment (``routers/access_profiles``), an identity update (``routers/
identities``) and a manual run (the routers).
"""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

EMPTY_COUNTS: dict[str, int] = {
    "policies_evaluated": 0,
    "violations_opened": 0,
    "violations_resolved": 0,
    "risk_evaluated": 0,
}


async def after_access_change(
    db: AsyncSession,
    *,
    identity_ids: set[int] | None = None,
    policy_ids: list[int] | None = None,
    include_sod: bool = True,
    include_risk: bool = True,
) -> dict[str, int]:
    """Re-evaluate SoD policies and risk signals; returns counts and never raises.

    ``identity_ids=None`` recomputes everything (a policy changed); a set recomputes only
    those identities (an assignment touched them). Writes no audit entry.
    """
    counts = dict(EMPTY_COUNTS)
    if include_sod:
        try:
            from app.services.sod.evaluation import evaluate_all

            results = await evaluate_all(db, policy_ids=policy_ids, identity_ids=identity_ids)
            for result in results:
                counts["policies_evaluated"] += 1
                counts["violations_opened"] += result.opened
                counts["violations_resolved"] += result.resolved
        except Exception as exc:  # pragma: no cover - defensive: evaluation must not break sync
            logger.warning("SoD evaluation after access change failed: %s", exc)
    if include_risk:
        try:
            from app.services.risk.engine import evaluate

            outcome = await evaluate(db, identity_ids=identity_ids)
            counts["risk_evaluated"] = outcome.evaluated
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("Risk evaluation after access change failed: %s", exc)
    return counts


async def sync_end(db: AsyncSession, *, source_id: int, actor: str) -> dict[str, int]:
    """The sync-end hook: identities with an account on the source, inside a savepoint.

    Runs both evaluations for the identities the sync touched and audits the counts. Never
    raises and never commits: the sync's own transaction carries the rows.
    """
    from app.core.audit import append_audit
    from app.models.account import Account

    try:
        rows = await db.execute(select(Account.identity_id).where(Account.source_id == source_id))
        identity_ids = {int(row[0]) for row in rows.all()}
        if not identity_ids:
            return dict(EMPTY_COUNTS)
        async with db.begin_nested():
            counts = await after_access_change(db, identity_ids=identity_ids)
        if counts["policies_evaluated"] or counts["risk_evaluated"]:
            await append_audit(
                db,
                actor=actor,
                action="policy.evaluate",
                entity_type="data_source",
                entity_id=source_id,
                details={"source_id": source_id, "trigger": "sync", **counts},
                ip_address=None,
            )
        return counts
    except Exception as exc:  # pragma: no cover - defensive: never fail the sync
        logger.warning("Policy evaluation after sync of source %s failed: %s", source_id, exc)
        return dict(EMPTY_COUNTS)
