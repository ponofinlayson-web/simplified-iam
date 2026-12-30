"""Decisions on an access request: parallel approvals, the self-approval override hook.

Self-approval is impossible by default for the **recipient** and the **requester**: a role that
resolves to either is created ``locked`` with a pending ``self_approval_overrides`` row, and the
request waits in ``pending_override`` until an administrator approves (the row becomes ``pending``
and that person may decide) or rejects (the row is ``skipped`` and the administrators take it).
Any rejected row rejects the request; when nothing is open the request is approved and a grant
task is opened for the technician.
"""

from __future__ import annotations

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.models.mixins import utcnow
from app.models.requests import (
    OPEN_REQUEST_STATUSES,
    AccessRequest,
    AccessRequestApproval,
)
from app.models.routing import SelfApprovalOverride
from app.models.user import User
from app.services.policies import close_all_for_reference, close_for_recipient
from app.services.requests.common import (
    RequestError,
    actor_identity_id,
    approvals_of,
    overrides_of,
)
from app.services.requests.fulfilment import open_grant_task
from app.services.requests.notifications import (
    notify_approvers,
    notify_outcome,
)
from app.services.requests.routing import (
    LOCK_REASON,
    RouteStep,
)

OPEN_STATUSES = OPEN_REQUEST_STATUSES


# ------------------------------------------------------------------------------------------
# Decide
# -----------------------------------------------------------------------------------------


async def decide(
    db: AsyncSession,
    user: User,
    request: AccessRequest,
    approval_id: int,
    *,
    decision: str,
    comment: str | None = None,
    ip_address: str | None = None,
) -> AccessRequest:
    """One approver decides their row (compare-and-set); the request follows the rows."""
    if decision not in ("approved", "rejected"):
        raise RequestError(422, "decision must be approved or rejected")
    if decision == "rejected" and not (comment or "").strip():
        raise RequestError(400, "A comment is required to reject an access request")
    if request.status not in ("pending", "pending_override"):
        raise RequestError(409, f"This request was already {request.status}")
    row = await db.get(AccessRequestApproval, approval_id)
    if row is None or row.request_id != request.id:
        raise RequestError(404, "Approval not found")
    actor_id = await actor_identity_id(db, user)
    is_admin = user.role == "admin"
    await _ensure_may_decide(db, row, request, actor_id=actor_id, is_admin=is_admin, user=user)
    claimed = await db.execute(
        update(AccessRequestApproval)
        .where(
            AccessRequestApproval.id == row.id,
            AccessRequestApproval.status.in_(("pending", "locked")),
        )
        .values(
            status=decision,
            comment=(comment or "").strip() or None,
            decided_at=utcnow(),
            decided_by=user.username,
        )
    )
    if claimed.rowcount != 1:
        raise RequestError(409, "This approval was decided by somebody else meanwhile")
    await db.refresh(row)
    await append_audit(
        db,
        actor=user.username,
        action="request.decide",
        entity_type="access_request",
        entity_id=request.id,
        details={
            "approval_id": row.id,
            "role": row.role,
            "decision": decision,
            "comment": row.comment,
            "override_id": row.override_id,
            "policy_flags_count": len(request.policy_flags or []),
        },
        ip_address=ip_address,
    )
    await close_all_for_reference(db, reference_type="access_request_approval", reference_id=row.id)
    await close_for_recipient(
        db,
        event_key="access_request_approval_pending",
        reference_type="access_request",
        reference_id=request.id,
        user_id=user.id,
    )
    await recompute_status(db, request, actor=user.username, ip_address=ip_address)
    await db.flush()
    return request


async def _ensure_may_decide(
    db: AsyncSession,
    row: AccessRequestApproval,
    request: AccessRequest,
    *,
    actor_id: int | None,
    is_admin: bool,
    user: User,
) -> SelfApprovalOverride | None:
    """The actor must hold the row (or be an admin) and never be the locked person."""
    override: SelfApprovalOverride | None = None
    if row.status == "locked":
        override = await approved_override_for(db, row)
        if override is None:
            raise RequestError(
                403,
                "This approval is locked: you are the recipient or the requester, so an "
                "administrator must approve a self-approval override first.",
                code="self_approval_requires_override",
            )
    elif row.status != "pending":
        raise RequestError(409, f"This approval was already {row.status}")
    if is_admin:
        # An admin may decide any row except one about themselves without an approved override.
        if (
            row.assignee_identity_id is not None
            and row.assignee_identity_id == actor_id
            and override is None
        ):
            raise RequestError(
                403,
                "You cannot approve access for yourself: request an override or reassign "
                "the approval.",
                code="self_approval_requires_override",
            )
        return override
    if row.assignee_identity_id is None or row.assignee_identity_id != actor_id:
        raise RequestError(403, "You are not an approver for this request")
    return override


async def approved_override_for(
    db: AsyncSession, row: AccessRequestApproval
) -> SelfApprovalOverride | None:
    """The approved override that unlocks a row (the row's own, else any approved one)."""
    if row.override_id is not None:
        override = await db.get(SelfApprovalOverride, row.override_id)
        if override is not None and override.status == "approved":
            return override
    return await db.scalar(
        select(SelfApprovalOverride)
        .where(
            SelfApprovalOverride.reference_type == "access_request_approval",
            SelfApprovalOverride.reference_id == row.id,
            SelfApprovalOverride.status == "approved",
        )
        .limit(1)
    )


async def recompute_status(
    db: AsyncSession, request: AccessRequest, *, actor: str, ip_address: str | None
) -> None:
    """Re-read the rows: any rejected → rejected; nothing open → approved + grant task."""
    rows = await approvals_of(db, request.id)
    if any(row.status == "rejected" for row in rows):
        request.status = "rejected"
        request.decided_at = utcnow()
        for row in rows:
            if row.status in ("pending", "locked"):
                row.status = "skipped"
                row.skip_reason = "request rejected"
        await close_all_for_reference(db, reference_type="access_request", reference_id=request.id)
        await close_open_overrides(db, request, note="request rejected")
        await notify_outcome(db, request, event_key="request_rejected")
    elif any(row.status in ("pending", "locked") for row in rows):
        request.status = (
            "pending_override" if any(row.status == "locked" for row in rows) else "pending"
        )
    else:
        request.approved_at = utcnow()
        request.decided_at = request.decided_at or utcnow()
        await close_all_for_reference(db, reference_type="access_request", reference_id=request.id)
        # Phase N: a future ``starts_at`` defers the grant — the request waits in ``scheduled``
        # and the leased ``time_bound_access`` job opens the grant task at that time.
        if request.starts_at is not None and request.starts_at > utcnow():
            request.status = "scheduled"
        else:
            request.status = "approved"
            task = await open_grant_task(db, request, actor=actor, ip_address=ip_address)
            request.fulfilment_task_id = task.id
        await notify_outcome(db, request, event_key="request_approved")


async def close_open_overrides(db: AsyncSession, request: AccessRequest, *, note: str) -> None:
    """Pending overrides of a closed request are rejected so nobody decides a dead request."""
    for override in await overrides_of(db, request.id):
        if override.status != "pending":
            continue
        override.status = "rejected"
        override.decided_at = utcnow()
        override.decided_by = "system"
        override.decision_note = note
        await close_all_for_reference(
            db, reference_type="self_approval_override", reference_id=override.id
        )


# ------------------------------------------------------------------------------------------
# Override decision hook (Run 1's decide_override calls this for request approvals)
# -----------------------------------------------------------------------------------------


async def apply_override_decision(
    db: AsyncSession, override: SelfApprovalOverride, *, approve: bool, actor: str
) -> None:
    """Approved → the row is ``pending``; rejected → ``skipped`` + admin fallback."""
    if override.reference_type != "access_request_approval":
        return
    row = await db.get(AccessRequestApproval, override.reference_id)
    if row is None:
        return
    request = await db.get(AccessRequest, row.request_id)
    if request is None or request.status not in ("pending", "pending_override"):
        return
    row.override_id = override.id
    if approve:
        row.status = "pending"
        row.skip_reason = None
    else:
        row.status = "skipped"
        row.skip_reason = "self-approval denied"
        has_admin = await db.scalar(
            select(func.count())
            .select_from(AccessRequestApproval)
            .where(
                AccessRequestApproval.request_id == request.id,
                AccessRequestApproval.assignee_identity_id.is_(None),
            )
        )
        if not int(has_admin or 0):
            db.add(
                AccessRequestApproval(
                    request_id=request.id,
                    role="administrator",
                    assignee_identity_id=None,
                    status="pending",
                )
            )
            await db.flush()
    await recompute_status(db, request, actor=actor, ip_address=None)
    if approve:
        await notify_approvers(
            db, request, steps=await pending_steps(db, request), skip_locked=True
        )
    await db.flush()


async def pending_steps(db: AsyncSession, request: AccessRequest) -> list[RouteStep]:
    """The still-open rows as route steps (used to notify after an override decision)."""
    return [
        RouteStep(
            role=row.role,
            assignee_identity_id=row.assignee_identity_id,
            locked=row.status == "locked",
            lock_reason=row.skip_reason if row.status == "locked" else None,
        )
        for row in await approvals_of(db, request.id)
        if row.status in ("pending", "locked")
    ]


__all__ = [
    "LOCK_REASON",
    "OPEN_STATUSES",
    "approved_override_for",
    "apply_override_decision",
    "decide",
    "pending_steps",
    "recompute_status",
]
