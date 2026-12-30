"""Serialisers of access requests (list rows, pending cards, routing preview)."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.access_profile import AccessProfile
from app.models.identity import Identity
from app.models.requests import AccessRequest, AccessRequestApproval
from app.models.source import DataSource
from app.models.user import User
from app.schemas.requests import (
    PendingApprovalOut,
    RequestEntitlementRef,
    RequestListRow,
    RouteStepOut,
)
from app.services.requests.common import name_of
from app.services.requests.routing import ADMIN_LABEL, RequestRoute, route_sentence


def person_label(identity: Identity | None) -> str:
    return name_of(identity) if identity is not None else "Somebody"


async def row_out(
    db: AsyncSession, row: AccessRequest, *, viewer_identity_id: int | None = None
) -> RequestListRow:
    """One list row with the names a table needs and the viewer's own approval (if any)."""
    identity = await db.get(Identity, row.identity_id)
    profile = await db.get(AccessProfile, row.access_profile_id)
    source = await db.get(DataSource, row.source_id)
    requested_by = await db.get(User, row.requested_by_user_id)
    pending = int(
        await db.scalar(
            select(func.count())
            .select_from(AccessRequestApproval)
            .where(
                AccessRequestApproval.request_id == row.id,
                AccessRequestApproval.status.in_(("pending", "locked")),
            )
        )
        or 0
    )
    mine: AccessRequestApproval | None = None
    if viewer_identity_id is not None:
        mine = await db.scalar(
            select(AccessRequestApproval).where(
                AccessRequestApproval.request_id == row.id,
                AccessRequestApproval.assignee_identity_id == viewer_identity_id,
            )
        )
    return RequestListRow(
        id=row.id,
        status=row.status,
        identity_id=row.identity_id,
        identity_username=identity.username if identity else None,
        identity_name=person_label(identity) if identity else None,
        identity_email=identity.email if identity else None,
        requested_by_user_id=row.requested_by_user_id,
        requested_by=requested_by.username if requested_by else None,
        on_behalf=row.on_behalf,
        access_profile_id=row.access_profile_id,
        profile_name=profile.name if profile else None,
        source_id=row.source_id,
        source_name=source.name if source else None,
        justification=row.justification,
        starts_at=row.starts_at,
        expires_at=row.expires_at,
        approved_at=row.approved_at,
        decided_at=row.decided_at,
        closed_at=row.closed_at,
        created_at=row.created_at,
        fulfilment_task_id=row.fulfilment_task_id,
        needs_override=row.status == "pending_override",
        pending_approvals=pending,
        my_approval_id=mine.id if mine else None,
        my_approval_status=mine.status if mine else None,
        my_role=mine.role if mine else None,
    )


async def entitlement_refs(profile: AccessProfile | None) -> list[RequestEntitlementRef]:
    if profile is None:
        return []
    return [
        RequestEntitlementRef(
            id=item.id,
            name=item.name,
            display_name=item.display_name,
            is_privileged=item.is_privileged,
            entitlement_type=item.entitlement_type,
        )
        for item in profile.entitlements
    ]


async def pending_card_out(
    db: AsyncSession, approval: AccessRequestApproval, request: AccessRequest
) -> PendingApprovalOut:
    """One approvals-work-queue card: the row plus enough of the request to decide."""
    identity = await db.get(Identity, request.identity_id)
    profile = await db.get(AccessProfile, request.access_profile_id)
    source = await db.get(DataSource, request.source_id)
    requested_by = await db.get(User, request.requested_by_user_id)
    return PendingApprovalOut(
        approval_id=approval.id,
        role=approval.role,
        status=approval.status,
        locked=approval.status == "locked",
        lock_reason=approval.skip_reason,
        request_id=request.id,
        request_status=request.status,
        identity_id=request.identity_id,
        identity_name=person_label(identity) if identity else None,
        identity_email=identity.email if identity else None,
        requested_by=requested_by.username if requested_by else None,
        on_behalf=request.on_behalf,
        profile_id=request.access_profile_id,
        profile_name=profile.name if profile else None,
        source_id=request.source_id,
        source_name=source.name if source else None,
        justification=request.justification,
        created_at=request.created_at,
        policy_flags=request.policy_flags,
        entitlements=await entitlement_refs(profile),
    )


async def routing_out(
    db: AsyncSession,
    route: RequestRoute,
    *,
    access_profile_id: int,
    identity_id: int,
) -> dict:
    """The "who approves" preview: every role, with names and the locked flag."""
    names: list[str] = []
    steps: list[RouteStepOut] = []
    for step in route.steps:
        role_label = step.role.replace("_", " ")
        person = None
        delegated = None
        if step.assignee_identity_id is None:
            names.append(f"{ADMIN_LABEL} ({role_label})")
        else:
            person = await db.get(Identity, step.assignee_identity_id)
            if step.delegated_from_identity_id is not None:
                delegator = await db.get(Identity, step.delegated_from_identity_id)
                delegated = person_label(delegator) if delegator else None
                names.append(
                    f"{person_label(person)} for {delegated or 'the delegator'} ({role_label})"
                )
            else:
                names.append(f"{person_label(person)} ({role_label})")
        steps.append(
            RouteStepOut(
                role=step.role,
                assignee_identity_id=step.assignee_identity_id,
                assignee_name=None if person is None else person_label(person),
                delegated_from_identity_id=step.delegated_from_identity_id,
                delegated_from_name=delegated,
                locked=step.locked,
                lock_reason=step.lock_reason,
            )
        )
    return {
        "access_profile_id": access_profile_id,
        "identity_id": identity_id,
        "roles": list(route.roles),
        "steps": steps,
        "skipped": list(route.skipped),
        "admin_fallback": route.admin_fallback,
        "needs_override": route.needs_override,
        "sentence": route_sentence(names, locked=route.needs_override),
    }
