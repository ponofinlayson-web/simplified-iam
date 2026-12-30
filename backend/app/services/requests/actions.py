"""Reassignment, cancellation and comments of access requests.

Reassignment resolves the target through the same route resolver with the recipient and the
requester excluded — a target that lands on either is a ``400``. A ``locked`` row can be
reassigned instead of overridden. Cancellation closes the open rows, the pending overrides and
the grant task, and every approver is told.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.models.identity import Identity
from app.models.mixins import utcnow
from app.models.requests import AccessRequest, AccessRequestApproval, AccessRequestComment
from app.models.user import User
from app.services.policies import close_all_for_reference
from app.services.requests.common import (
    RequestError,
    actor_identity_id,
    approvals_of,
    excluded_identity_ids,
    grant_task_of,
    requester_identity,
)
from app.services.requests.lifecycle import close_open_overrides, recompute_status
from app.services.requests.notifications import notify_outcome, notify_reassignment
from app.services.requests.routing import resolve_request_route
from app.services.routing import identity_label, load_routing_settings

# ------------------------------------------------------------------------------------------
# Reassign / cancel / comments
# -----------------------------------------------------------------------------------------


async def reassign_approval(
    db: AsyncSession,
    user: User,
    request: AccessRequest,
    approval_id: int,
    *,
    target_role: str,
    target_identity_id: int | None,
    reason: str,
    ip_address: str | None = None,
) -> AccessRequestApproval:
    """Move an approval to manager / source owner / technician / other — never recipient or
    requester (400). A locked row may be reassigned instead of overridden."""
    from app.models.access_profile import AccessProfile
    from app.models.source import DataSource

    if not (reason or "").strip():
        raise RequestError(400, "A reason is required to reassign an approval")
    if target_role not in ("manager", "source_owner", "technician", "other"):
        raise RequestError(422, "target_role must be manager, source owner, technician or other")
    if request.status not in ("pending", "pending_override"):
        raise RequestError(409, f"Cannot reassign an approval of a {request.status} request")
    row = await db.get(AccessRequestApproval, approval_id)
    if row is None or row.request_id != request.id:
        raise RequestError(404, "Approval not found")
    if row.status not in ("pending", "locked"):
        raise RequestError(
            409, f"Only a pending or locked approval can be reassigned ({row.status})"
        )
    actor_id = await actor_identity_id(db, user)
    is_admin = user.role == "admin"
    if not is_admin and row.assignee_identity_id != actor_id:
        raise RequestError(403, "You are not the assignee for this approval")
    recipient = await db.get(Identity, request.identity_id)
    requester = await requester_identity(db, request)
    excluded = excluded_identity_ids(recipient, requester)
    if target_role == "other":
        if target_identity_id is None:
            raise RequestError(400, "Pick an identity for 'other'")
        if target_identity_id in excluded:
            raise RequestError(
                400, "An approval cannot be assigned to the recipient or the requester"
            )
    profile = await db.get(AccessProfile, request.access_profile_id)
    source = await db.get(DataSource, request.source_id)
    settings = await load_routing_settings(db)
    route = await resolve_request_route(
        db,
        [target_role],
        identity=recipient,
        source=source,
        settings=settings,
        exclude_identity_ids=excluded,
        other_identity_id=(
            target_identity_id
            if target_role == "other"
            else (profile.route_other_identity_id if profile else None)
        ),
        honor_delegation=True,
    )
    step = next((item for item in route.steps if not item.locked), None)
    if step is None or step.role == "administrator":
        raise RequestError(
            400, f"Nobody matches '{target_role}' for this request; pick another target"
        )
    previous = row.assignee_identity_id
    row.assignee_identity_id = step.assignee_identity_id
    row.delegated_from_identity_id = step.delegated_from_identity_id
    row.reassigned_from_identity_id = previous
    row.reassigned_by = user.username
    row.reassigned_at = utcnow()
    row.reassignment_reason = reason.strip()
    if row.status == "locked":
        row.status = "pending"
        row.skip_reason = None
        row.override_id = None
        # The conflict is gone: the pending override is closed so nobody decides a dead request.
        await close_open_overrides(
            db,
            request,
            note=(
                "Superseded: the approval was reassigned to "
                f"{await identity_label(db, step.assignee_identity_id) or 'someone else'}"
            ),
        )
    await db.flush()
    await append_audit(
        db,
        actor=user.username,
        action="approval.reassign",
        entity_type="access_request_approval",
        entity_id=row.id,
        details={
            "request_id": request.id,
            "from_identity_id": previous,
            "to_identity_id": row.assignee_identity_id,
            "to_role": step.role,
            "reason": reason.strip(),
        },
        ip_address=ip_address,
    )
    await notify_reassignment(db, request, row, reason=reason.strip())
    await recompute_status(db, request, actor=user.username, ip_address=ip_address)
    await db.flush()
    return row


async def cancel_request_core(
    db: AsyncSession,
    user: User,
    request: AccessRequest,
    *,
    comment: str | None = None,
) -> AccessRequest:
    """The cancel mutation without an audit entry (reused by the single- and bulk-cancel
    endpoints; the bulk route writes one audit entry for the whole batch)."""
    if request.status in ("rejected", "cancelled", "fulfilled"):
        raise RequestError(409, f"Cannot cancel a {request.status} request")
    is_admin = user.role == "admin"
    actor_id = await actor_identity_id(db, user)
    is_participant = request.requested_by_user_id == user.id or (
        actor_id is not None and actor_id == request.identity_id
    )
    if not is_admin and not is_participant:
        raise RequestError(403, "Only the recipient, the requester or an administrator can cancel")
    if not is_admin and request.status == "approved":
        raise RequestError(
            409,
            "This request is already approved and waiting to be granted; ask an administrator "
            "to cancel it",
        )
    request.status = "cancelled"
    request.closed_at = utcnow()
    request.decided_at = request.decided_at or utcnow()
    request.cancelled_by_user_id = user.id
    for row in await approvals_of(db, request.id):
        if row.status in ("pending", "locked"):
            row.status = "skipped"
            row.skip_reason = "request cancelled"
    await close_open_overrides(db, request, note="request cancelled")
    task = await grant_task_of(db, request)
    if task is not None and task.status in ("open", "done"):
        task.status = "cancelled"
        task.cancelled_by = user.username
        task.cancelled_at = utcnow()
        task.cancel_note = (comment or "request cancelled").strip()
    if (comment or "").strip():
        db.add(
            AccessRequestComment(
                request_id=request.id,
                author_user_id=user.id,
                author=user.username,
                body=comment.strip(),
            )
        )
    for reference_type, reference_id in (
        ("access_request", request.id),
        ("remediation_task", task.id if task else request.id),
    ):
        if reference_type == "remediation_task" and task is None:
            continue
        await close_all_for_reference(db, reference_type=reference_type, reference_id=reference_id)
    await notify_outcome(db, request, event_key="request_cancelled")
    await db.flush()
    return request


async def cancel_request(
    db: AsyncSession,
    user: User,
    request: AccessRequest,
    *,
    comment: str | None = None,
    ip_address: str | None = None,
) -> AccessRequest:
    """Recipient or requester while open; an administrator any time before fulfilled."""
    task = await grant_task_of(db, request)
    await cancel_request_core(db, user, request, comment=comment)
    await append_audit(
        db,
        actor=user.username,
        action="request.cancel",
        entity_type="access_request",
        entity_id=request.id,
        details={
            "comment": (comment or "").strip() or None,
            "task_id": task.id if task else None,
        },
        ip_address=ip_address,
    )
    return request


async def add_comment(
    db: AsyncSession,
    user: User,
    request: AccessRequest,
    *,
    body: str,
    ip_address: str | None = None,
) -> AccessRequestComment:
    """A participant or an administrator adds a note."""
    if not (body or "").strip():
        raise RequestError(400, "A comment cannot be empty")
    row = AccessRequestComment(
        request_id=request.id,
        author_user_id=user.id,
        author=user.username,
        body=body.strip(),
    )
    db.add(row)
    await db.flush()
    await append_audit(
        db,
        actor=user.username,
        action="request.comment",
        entity_type="access_request",
        entity_id=request.id,
        details={"comment_id": row.id},
        ip_address=ip_address,
    )
    await db.flush()
    return row


__all__ = ["add_comment", "cancel_request", "reassign_approval"]
