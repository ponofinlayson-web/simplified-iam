"""Approver delegation (Phase N): resolve who acts for an approver, lazily.

A delegation is checked at route-resolution time (``active = starts_at <= utcnow() < ends_at``
and not cancelled), so no scheduler job is needed to expire one. :func:`active_delegate` is a
read-only lookup; the write side (create/supersede/cancel) lives in
:mod:`app.routers.delegations`.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.delegation import ApprovalDelegation
from app.models.identity import Identity
from app.models.mixins import utcnow


async def active_delegate(
    db: AsyncSession, identity_id: int
) -> tuple[ApprovalDelegation, Identity] | None:
    """The delegator's active in-window delegation and its delegate, or ``None``.

    Most recent wins if more than one is somehow active (normally impossible — a new active
    delegation supersedes the prior one).
    """
    now = utcnow()
    delegation = await db.scalar(
        select(ApprovalDelegation)
        .where(
            ApprovalDelegation.delegator_identity_id == identity_id,
            ApprovalDelegation.status == "active",
            ApprovalDelegation.starts_at <= now,
            ApprovalDelegation.ends_at > now,
        )
        .order_by(ApprovalDelegation.id.desc())
        .limit(1)
    )
    if delegation is None:
        return None
    delegate = await db.get(Identity, delegation.delegate_identity_id)
    if delegate is None:
        return None
    return delegation, delegate
