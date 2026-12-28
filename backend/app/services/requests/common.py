"""Shared helpers of the access-request services: errors, reads, identity predicates."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.access_profile import AccessProfile
from app.models.account import Account
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.models.remediation import RemediationTask
from app.models.requests import (
    OPEN_REQUEST_STATUSES,
    AccessRequest,
    AccessRequestApproval,
    AccessRequestComment,
)
from app.models.routing import SelfApprovalOverride
from app.models.user import User
from app.services.campaign_errors import CampaignError

OPEN_STATUSES = OPEN_REQUEST_STATUSES


class RequestError(CampaignError):
    """An access-request rule violation (mapped to ``{detail}`` like campaign errors)."""

    def __init__(
        self,
        status_code: int,
        detail: str,
        *,
        code: str | None = None,
        violations: list[dict] | None = None,
    ) -> None:
        super().__init__(status_code, detail, code=code)
        self.violations = violations


def name_of(identity: Identity | None) -> str:
    """The name a sentence uses for an identity."""
    if identity is None:
        return "This person"
    return identity.display_name or identity.username


async def actor_identity(db: AsyncSession, user: User | None) -> Identity | None:
    """The identity linked to a login (by ``identity_id``, else by username)."""
    if user is None:
        return None
    if user.identity_id is not None:
        return await db.get(Identity, user.identity_id)
    return await db.scalar(select(Identity).where(Identity.username == user.username))


async def actor_identity_id(db: AsyncSession, user: User | None) -> int | None:
    identity = await actor_identity(db, user)
    return identity.id if identity else None


async def get_request(db: AsyncSession, request_id: int) -> AccessRequest:
    row = await db.get(AccessRequest, request_id)
    if row is None:
        raise RequestError(404, "Access request not found")
    return row


async def profile_of(db: AsyncSession, request: AccessRequest) -> AccessProfile:
    profile = await db.get(AccessProfile, request.access_profile_id)
    if profile is None:  # pragma: no cover - FK protects this
        raise RequestError(404, "Access profile not found")
    return profile


async def requester_identity(db: AsyncSession, request: AccessRequest) -> Identity | None:
    user = await db.get(User, request.requested_by_user_id)
    return await actor_identity(db, user)


async def approvals_of(db: AsyncSession, request_id: int) -> list[AccessRequestApproval]:
    """The request's approval rows in creation order."""
    return list(
        (
            await db.execute(
                select(AccessRequestApproval)
                .where(AccessRequestApproval.request_id == request_id)
                .order_by(AccessRequestApproval.id)
            )
        ).scalars()
    )


async def comments_of(db: AsyncSession, request_id: int) -> list[AccessRequestComment]:
    return list(
        (
            await db.execute(
                select(AccessRequestComment)
                .where(AccessRequestComment.request_id == request_id)
                .order_by(AccessRequestComment.id)
            )
        ).scalars()
    )


async def overrides_of(db: AsyncSession, request_id: int) -> list[SelfApprovalOverride]:
    approval_ids = [row.id for row in await approvals_of(db, request_id)]
    if not approval_ids:
        return []
    return list(
        (
            await db.execute(
                select(SelfApprovalOverride).where(
                    SelfApprovalOverride.reference_type == "access_request_approval",
                    SelfApprovalOverride.reference_id.in_(approval_ids),
                )
            )
        ).scalars()
    )


async def identity_holds_all(
    db: AsyncSession,
    identity_id: int,
    entitlement_ids: list[int],
    *,
    source_id: int | None = None,
) -> bool:
    """True when every entitlement is held through one of the identity's accounts."""
    if not entitlement_ids:
        return False
    query = (
        select(func.count(func.distinct(Entitlement.id)))
        .select_from(Account)
        .join(Account.entitlements)
        .where(Account.identity_id == identity_id, Entitlement.id.in_(entitlement_ids))
    )
    if source_id is not None:
        query = query.where(Account.source_id == source_id)
    return int(await db.scalar(query) or 0) == len(set(entitlement_ids))


async def open_request_count(db: AsyncSession, identity_id: int) -> int:
    return int(
        await db.scalar(
            select(func.count())
            .select_from(AccessRequest)
            .where(
                AccessRequest.identity_id == identity_id,
                AccessRequest.status.in_(OPEN_STATUSES),
            )
        )
        or 0
    )


async def profile_privileged(db: AsyncSession, profile: AccessProfile) -> bool:
    """A profile is privileged when any entitlement is privileged (catalog inheritance included)."""
    from app.services.catalog.queries import effective_entitlement_privileged

    if not profile.entitlements:
        return False
    count = await db.scalar(
        select(func.count())
        .select_from(Entitlement)
        .where(
            Entitlement.id.in_([item.id for item in profile.entitlements]),
            effective_entitlement_privileged(),
        )
    )
    return int(count or 0) > 0


async def grant_task_of(db: AsyncSession, request: AccessRequest) -> RemediationTask | None:
    if request.fulfilment_task_id is None:
        return None
    return await db.get(RemediationTask, request.fulfilment_task_id)


async def participant_identity_ids(db: AsyncSession, request: AccessRequest) -> set[int | None]:
    """Recipient, requester identity and every assignee — who may read the request."""
    ids: set[int | None] = {request.identity_id}
    requester = await requester_identity(db, request)
    if requester is not None:
        ids.add(requester.id)
    for row in await approvals_of(db, request.id):
        ids.add(row.assignee_identity_id)
    return ids


def excluded_identity_ids(recipient: Identity, requester: Identity | None) -> set[int | None]:
    """Nobody is ever asked to approve their own access or a request they made."""
    return {recipient.id, requester.id if requester else None}


def timeline_of(request: AccessRequest, task: RemediationTask | None) -> list[dict[str, Any]]:
    """The step bar's data: submitted → approved → granted → verified/closed."""
    timeline: list[dict[str, Any]] = [
        {
            "at": request.created_at,
            "event": "submitted",
            "by": None,
        }
    ]
    if request.approved_at:
        timeline.append({"at": request.approved_at, "event": "approved", "by": None})
    if task is not None and task.done_at:
        timeline.append({"at": task.done_at, "event": "granted", "by": task.done_by})
    if task is not None and task.detected_at:
        timeline.append({"at": task.detected_at, "event": "verified by sync", "by": "system"})
    if request.status == "rejected" and request.decided_at:
        timeline.append({"at": request.decided_at, "event": "rejected", "by": None})
    if request.closed_at:
        timeline.append(
            {
                "at": request.closed_at,
                "event": "fulfilled" if request.status == "fulfilled" else "closed",
                "by": None,
            }
        )
    return timeline
