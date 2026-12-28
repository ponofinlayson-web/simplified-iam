"""Evaluate every active SoD policy against every identity's effective access.

Evaluation is **idempotent** and never loses history: an open violation for a (policy,
identity) pair is updated in place (evidence refreshed, ``last_seen_at`` moved), a pair that no
longer conflicts has its open row closed (``resolved_at``), and a pair that conflicts again
after a resolved row exists **reopens** that row (history kept, no second row — the unique key
is (policy, identity)). ``policy.change`` / ``policy.evaluate`` audit entries are written by the
callers (the router / the sync-end hook), never here.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.identity import Identity
from app.models.sod import PolicyViolation, SodPolicy
from app.services.sod.matching import (
    ResolvedSide,
    effective_access,
    resolve_side,
    scope_identities,
    side_hits,
)

OPEN_STATUSES = ("open", "acknowledged")


@dataclass
class EvaluationResult:
    policy: SodPolicy
    opened: int = 0
    updated: int = 0
    resolved: int = 0
    acknowledged: int = 0
    unchanged: int = 0
    # Open + acknowledged rows of this policy after the run (the brief's ``violations`` count).
    violations: int = 0

    @property
    def touched(self) -> int:
        return self.opened + self.updated + self.resolved


def build_evidence(
    side_a: ResolvedSide,
    side_b: ResolvedSide,
    hits_a: dict[int, list[str]],
    hits_b: dict[int, list[str]],
) -> dict[str, Any]:
    def side_out(side: ResolvedSide, hits: dict[int, list[str]]) -> list[dict[str, Any]]:
        out = []
        for entitlement_id, labels in sorted(hits.items()):
            out.append(
                {
                    "entitlement_id": entitlement_id,
                    "entitlement_name": side.entitlement_names.get(entitlement_id, ""),
                    "matched_via": labels,
                }
            )
        return out

    return {"side_a": side_out(side_a, hits_a), "side_b": side_out(side_b, hits_b)}


async def evaluate_policy(
    db: AsyncSession,
    policy: SodPolicy,
    *,
    identity_ids: set[int] | None = None,
    access: dict[int, set[int]] | None = None,
    now=None,
) -> EvaluationResult:
    """Evaluate one policy; returns what changed. Commits nothing.

    Idempotent: a second run over unchanged access changes nothing. A policy scoped to
    sources (``source_scope``) only applies to identities with an account on one of them.
    """
    from app.models.mixins import utcnow

    stamp = now or utcnow()
    result = EvaluationResult(policy=policy)
    if not policy.is_active:
        return result

    side_a = await resolve_side(db, policy.side_a or [])
    side_b = await resolve_side(db, policy.side_b or [])
    open_rows = await db.execute(
        select(PolicyViolation).where(
            PolicyViolation.policy_id == policy.id,
            PolicyViolation.status.in_(OPEN_STATUSES),
        )
    )
    existing = {int(row.identity_id): row for row in open_rows.scalars().all()}
    if identity_ids is not None:
        existing = {key: row for key, row in existing.items() if key in identity_ids}

    if not side_a.entitlement_ids or not side_b.entitlement_ids:
        # An empty side can never conflict: close every open violation of this policy.
        for row in existing.values():
            row.status = "resolved"
            row.resolved_at = stamp
            result.resolved += 1
        policy.last_evaluated_at = stamp
        return result

    if access is None:
        identities = await db.execute(select(Identity.id))
        all_ids = {int(row[0]) for row in identities.all()}
        if identity_ids is not None:
            all_ids &= identity_ids
        if policy.source_scope:
            all_ids = await scope_identities(db, all_ids, policy.source_scope)
        access = await effective_access(db, all_ids)
    elif identity_ids is None:
        identity_ids = set(access)
    if policy.source_scope:
        identity_ids = await scope_identities(
            db, set(identity_ids) if identity_ids is not None else set(access), policy.source_scope
        )

    result.violations = len(existing)
    for identity_id in sorted(identity_ids if identity_ids is not None else access):
        held = access.get(identity_id, set())
        hits_a = side_hits(held, side_a)
        hits_b = side_hits(held, side_b)
        conflicting = bool(hits_a) and bool(hits_b)
        row = existing.get(identity_id)
        if conflicting:
            evidence = build_evidence(side_a, side_b, hits_a, hits_b)
            if row is None:
                previous = await db.execute(
                    select(PolicyViolation).where(
                        PolicyViolation.policy_id == policy.id,
                        PolicyViolation.identity_id == identity_id,
                        PolicyViolation.status == "resolved",
                    )
                )
                closed = previous.scalars().first()
                if closed is not None:
                    # The brief pins one row per (policy, identity): a conflict that comes back
                    # reopens the resolved row as a fresh ``open`` one (history in the dates).
                    _reopen(closed, policy, evidence, stamp)
                    result.opened += 1
                else:
                    db.add(
                        PolicyViolation(
                            policy_id=policy.id,
                            identity_id=identity_id,
                            evidence=evidence,
                            severity=policy.severity,
                            status="open",
                            first_seen_at=stamp,
                            last_seen_at=stamp,
                        )
                    )
                    result.opened += 1
            else:
                changed = row.evidence != evidence or row.severity != policy.severity
                row.evidence = evidence
                row.severity = policy.severity
                row.last_seen_at = stamp
                if (
                    row.status == "acknowledged"
                    and row.ack_until is not None
                    and row.ack_until <= stamp
                ):
                    # An acknowledgement that ran out while the conflict is still present reopens.
                    row.status = "open"
                    result.acknowledged += 1
                if changed:
                    result.updated += 1
                else:
                    result.unchanged += 1
            result.violations += 1
        elif row is not None:
            row.status = "resolved"
            row.resolved_at = stamp
            result.resolved += 1
            result.violations -= 1

    policy.last_evaluated_at = stamp
    return result


def _reopen(row: PolicyViolation, policy: SodPolicy, evidence: dict[str, Any], stamp) -> None:
    row.status = "open"
    row.severity = policy.severity
    row.evidence = evidence
    row.first_seen_at = stamp
    row.last_seen_at = stamp
    row.resolved_at = None
    row.ack_note = None
    row.ack_by = None
    row.ack_at = None
    row.ack_until = None


async def evaluate_all(
    db: AsyncSession,
    *,
    policy_ids: list[int] | None = None,
    identity_ids: set[int] | None = None,
) -> list[EvaluationResult]:
    """Evaluate the active policies (optionally only ``policy_ids``); returns the results."""
    query = select(SodPolicy).where(SodPolicy.is_active.is_(True))
    if policy_ids:
        query = query.where(SodPolicy.id.in_(policy_ids))
    policies = (await db.execute(query)).scalars().all()
    access = None
    if identity_ids is not None:
        access = await effective_access(db, identity_ids)
    results = []
    for policy in policies:
        results.append(
            await evaluate_policy(db, policy, identity_ids=identity_ids, access=access, now=None)
        )
    return results


async def open_violation_count(db: AsyncSession, identity_id: int) -> int:
    rows = await db.execute(
        select(PolicyViolation.id).where(
            PolicyViolation.identity_id == identity_id,
            PolicyViolation.status.in_(OPEN_STATUSES),
        )
    )
    return len(rows.all())


async def recompute_identity(
    db: AsyncSession, identity_ids: set[int], *, now=None
) -> list[EvaluationResult]:
    """Re-evaluate every active policy for the given identities (the manual-assignment hook)."""
    if not identity_ids:
        return []
    return await evaluate_all(db, identity_ids=identity_ids)


async def violations_for_access(
    db: AsyncSession,
    *,
    identity_id: int,
    added: set[int],
    removed: set[int] | None = None,
) -> list[dict[str, Any]]:
    """What-if: the conflicts an identity *would* have if ``added`` were granted.

    Returns the same violation shape the API serialises (``policy`` + ``evidence``) — used by
    the preventive checks (request submit, profile assignment) and the request modal preview.
    """
    removed = removed or set()
    conflicts: list[dict[str, Any]] = []
    policies = (
        (await db.execute(select(SodPolicy).where(SodPolicy.is_active.is_(True)))).scalars().all()
    )
    if not policies:
        return conflicts
    current = await effective_access(db, {identity_id})
    held = (current.get(identity_id, set()) - removed) | added
    for policy in policies:
        side_a = await resolve_side(db, policy.side_a or [])
        side_b = await resolve_side(db, policy.side_b or [])
        hits_a = side_hits(held, side_a)
        hits_b = side_hits(held, side_b)
        if not hits_a or not hits_b:
            continue
        conflicts.append(
            {
                "policy": {
                    "id": policy.id,
                    "name": policy.name,
                    "severity": policy.severity,
                    "enforcement": policy.enforcement,
                },
                "evidence": build_evidence(side_a, side_b, hits_a, hits_b),
            }
        )
    return conflicts
