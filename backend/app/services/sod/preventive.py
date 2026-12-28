"""Preventive checks: would a grant put both sides of a policy on one identity?

Called before access is granted — on request submit and on a direct profile assignment.
A ``block`` policy refuses the grant (409 with the conflicts), a ``warn`` policy lets it
through and returns the conflicts as flags for the caller to store / show. The check reads
only; it never writes a violation (that is the evaluator's job once the access exists).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.sod import SodPolicy
from app.services.sod.evaluation import build_evidence
from app.services.sod.matching import (
    effective_access,
    identity_source_ids,
    resolve_side,
    side_hits,
)


@dataclass
class PolicyCheck:
    """The outcome of checking one grant against every active policy."""

    conflicts: list[dict[str, Any]] = field(default_factory=list)
    blocking: list[dict[str, Any]] = field(default_factory=list)
    warning: list[dict[str, Any]] = field(default_factory=list)

    @property
    def blocked(self) -> bool:
        return bool(self.blocking)

    @property
    def names(self) -> list[str]:
        return [item["policy_name"] for item in self.conflicts]


def conflict_out(policy: SodPolicy, evidence: dict[str, Any]) -> dict[str, Any]:
    """The flat conflict shape every caller shares (409 body, ``policy_flags``, warnings)."""
    return {
        "policy_id": policy.id,
        "policy_name": policy.name,
        "severity": policy.severity,
        "enforcement": policy.enforcement,
        "evidence": evidence,
    }


async def check_additions(
    db: AsyncSession,
    *,
    identity_id: int,
    added_entitlement_ids: set[int] | None = None,
    added_profile_ids: set[int] | None = None,
    removed_entitlement_ids: set[int] | None = None,
    only_policy_ids: list[int] | None = None,
) -> PolicyCheck:
    """Check a prospective grant against every active policy.

    ``added_entitlement_ids`` are entitlement ids the identity would gain; an empty set with
    ``added_profile_ids`` resolves the profiles first. The identity's current effective access
    (minus ``removed_entitlement_ids``) is the baseline.
    """
    added = set(added_entitlement_ids or set())
    if added_profile_ids:
        from app.models.access_profile import access_profile_entitlements

        rows = await db.execute(
            select(access_profile_entitlements.c.entitlement_id).where(
                access_profile_entitlements.c.access_profile_id.in_(list(added_profile_ids))
            )
        )
        added |= {int(row[0]) for row in rows.all()}
    removed = set(removed_entitlement_ids or set())
    check = PolicyCheck()
    policies = (
        (await db.execute(select(SodPolicy).where(SodPolicy.is_active.is_(True)))).scalars().all()
    )
    if only_policy_ids is not None:
        policies = [policy for policy in policies if policy.id in only_policy_ids]
    if not policies or not added:
        return check
    current = await effective_access(db, {identity_id})
    held = (current.get(identity_id, set()) - removed) | added
    identity_sources = await identity_source_ids(db, identity_id)
    for policy in policies:
        if policy.source_scope and not (set(policy.source_scope) & identity_sources):
            continue
        side_a = await resolve_side(db, policy.side_a or [])
        side_b = await resolve_side(db, policy.side_b or [])
        hits_a = side_hits(held, side_a)
        hits_b = side_hits(held, side_b)
        if not hits_a or not hits_b:
            continue
        conflict = conflict_out(policy, build_evidence(side_a, side_b, hits_a, hits_b))
        check.conflicts.append(conflict)
        if policy.enforcement == "block":
            check.blocking.append(conflict)
        else:
            check.warning.append(conflict)
    return check
