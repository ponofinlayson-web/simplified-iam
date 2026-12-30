"""Read side of access requests: filtered lists, KPI stats, pending approvals, CSV."""

from __future__ import annotations

import csv
import io
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.access_profile import AccessProfile
from app.models.identity import Identity
from app.models.mixins import utcnow
from app.models.remediation import RemediationTask
from app.models.requests import AccessRequest, AccessRequestApproval
from app.services.requests.common import (
    OPEN_STATUSES,
    approvals_of,
    comments_of,
    name_of,
    overrides_of,
    requester_identity,
    timeline_of,
)

CSV_COLUMNS = (
    "id",
    "status",
    "identity",
    "identity_email",
    "requested_by",
    "on_behalf",
    "profile",
    "source",
    "justification",
    "route",
    "approvers",
    "approved_at",
    "decided_at",
    "closed_at",
    "fulfilment_task_id",
    "created_at",
)


async def list_requests(
    db: AsyncSession,
    *,
    status: str | None = None,
    access_profile_id: int | None = None,
    identity_id: int | None = None,
    needs_override: bool | None = None,
    q: str | None = None,
    mine_identity_id: int | None = None,
    mine_user_id: int | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[AccessRequest], int]:
    """Filtered list; ``mine_*`` restricts the rows to the caller's own requests."""
    query = select(AccessRequest).order_by(AccessRequest.id.desc())
    count_query = select(func.count()).select_from(AccessRequest)
    conditions: list[Any] = []
    if status:
        conditions.append(AccessRequest.status == status)
    if access_profile_id is not None:
        conditions.append(AccessRequest.access_profile_id == access_profile_id)
    if identity_id is not None:
        conditions.append(AccessRequest.identity_id == identity_id)
    if needs_override:
        conditions.append(AccessRequest.status == "pending_override")
    mine: list[Any] = []
    if mine_identity_id is not None:
        mine.append(AccessRequest.identity_id == mine_identity_id)
    if mine_user_id is not None:
        mine.append(AccessRequest.requested_by_user_id == mine_user_id)
    if mine:
        conditions.append(or_(*mine))
    if q:
        identity_ids = list(
            (
                await db.execute(
                    select(Identity.id).where(
                        Identity.username.ilike(f"%{q}%")
                        | Identity.display_name.ilike(f"%{q}%")
                        | Identity.email.ilike(f"%{q}%")
                    )
                )
            ).scalars()
        )
        profile_ids = list(
            (
                await db.execute(select(AccessProfile.id).where(AccessProfile.name.ilike(f"%{q}%")))
            ).scalars()
        )
        conditions.append(
            or_(
                AccessRequest.identity_id.in_(identity_ids),
                AccessRequest.access_profile_id.in_(profile_ids),
            )
        )
    for condition in conditions:
        query = query.where(condition)
        count_query = count_query.where(condition)
    total = int(await db.scalar(count_query) or 0)
    rows = (await db.execute(query.limit(limit).offset(offset))).scalars().all()
    return list(rows), total


async def stats(db: AsyncSession, *, identity_id: int | None = None) -> dict[str, int]:
    """KPI chips: open, waiting for an override, awaiting grant, 30-day outcomes."""
    since = utcnow()
    base = select(func.count()).select_from(AccessRequest)
    if identity_id is not None:
        base = base.where(AccessRequest.identity_id == identity_id)
    open_count = int(await db.scalar(base.where(AccessRequest.status.in_(OPEN_STATUSES))) or 0)
    pending_override = int(
        await db.scalar(base.where(AccessRequest.status == "pending_override")) or 0
    )
    awaiting = int(await db.scalar(base.where(AccessRequest.status == "approved")) or 0)
    fulfilled = int(
        await db.scalar(
            base.where(
                AccessRequest.status == "fulfilled",
                AccessRequest.closed_at >= since - timedelta(days=30),
            )
        )
        or 0
    )
    rejected = int(
        await db.scalar(
            base.where(
                AccessRequest.status == "rejected",
                AccessRequest.decided_at >= since - timedelta(days=30),
            )
        )
        or 0
    )
    scheduled = int(await db.scalar(base.where(AccessRequest.status == "scheduled")) or 0)
    expiring = int(
        await db.scalar(
            base.where(
                AccessRequest.status == "fulfilled",
                AccessRequest.expires_at.is_not(None),
                AccessRequest.expires_at >= since,
                AccessRequest.expires_at <= since + timedelta(days=30),
            )
        )
        or 0
    )
    return {
        "open": open_count,
        "pending_override": pending_override,
        "awaiting_fulfilment": awaiting,
        "fulfilled_30d": fulfilled,
        "rejected_30d": rejected,
        "scheduled": scheduled,
        "expiring_30d": expiring,
    }


async def pending_approvals(
    db: AsyncSession,
    *,
    actor_identity_id: int | None,
    is_admin: bool,
    include_locked: bool = False,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[tuple[AccessRequestApproval, AccessRequest]], int]:
    """Rows the actor may decide now: their assignee rows, or (admin) every open row.

    An assignee also sees their ``locked`` rows: they cannot decide those (an administrator
    approves a self-approval override first), but the card explains why."""
    query = (
        select(AccessRequestApproval, AccessRequest)
        .join(AccessRequest, AccessRequest.id == AccessRequestApproval.request_id)
        .where(AccessRequest.status.in_(("pending", "pending_override")))
    )
    if not is_admin:
        if actor_identity_id is None:
            return [], 0
        query = query.where(
            AccessRequestApproval.assignee_identity_id == actor_identity_id,
            AccessRequestApproval.status.in_(("pending", "locked")),
        )
    elif not include_locked:
        query = query.where(AccessRequestApproval.status != "locked")
    count = int(await db.scalar(select(func.count()).select_from(query.subquery())) or 0)
    rows = (
        await db.execute(query.order_by(AccessRequestApproval.id).limit(limit).offset(offset))
    ).all()
    return [(row[0], row[1]) for row in rows], count


async def request_out(db: AsyncSession, request: AccessRequest) -> dict[str, Any]:
    """Full detail: identity, requester, profile (entitlements + catalog), approvals,
    overrides, comments, fulfilment task and timeline."""
    from app.models.source import DataSource
    from app.models.user import User
    from app.services.catalog.queries import link_summaries
    from app.services.independence import override_out
    from app.services.remediation import task_out
    from app.services.requests.fulfilment import grant_checklist_out

    recipient = await db.get(Identity, request.identity_id)
    requester = await db.get(User, request.requested_by_user_id)
    requester_ident = await requester_identity(db, request)
    profile = await db.get(AccessProfile, request.access_profile_id)
    source = await db.get(DataSource, request.source_id)
    summaries = (
        await link_summaries(db, [item.id for item in profile.entitlements]) if profile else {}
    )
    task = (
        await db.get(RemediationTask, request.fulfilment_task_id)
        if request.fulfilment_task_id
        else None
    )
    approvals: list[dict[str, Any]] = []
    for row in await approvals_of(db, request.id):
        assignee = (
            await db.get(Identity, row.assignee_identity_id) if row.assignee_identity_id else None
        )
        delegator = (
            await db.get(Identity, row.delegated_from_identity_id)
            if row.delegated_from_identity_id
            else None
        )
        approvals.append(
            {
                "id": row.id,
                "role": row.role,
                "assignee_identity_id": row.assignee_identity_id,
                "assignee_name": name_of(assignee) if assignee else None,
                "assignee_email": assignee.email if assignee else None,
                "delegated_from_identity_id": row.delegated_from_identity_id,
                "delegated_from_name": name_of(delegator) if delegator else None,
                "status": row.status,
                "skip_reason": row.skip_reason,
                "comment": row.comment,
                "decided_at": row.decided_at,
                "decided_by": row.decided_by,
                "override_id": row.override_id,
                "reassigned": bool(row.reassigned_at),
                "reassigned_from_identity_id": row.reassigned_from_identity_id,
                "reassigned_by": row.reassigned_by,
                "reassigned_at": row.reassigned_at,
                "reassignment_reason": row.reassignment_reason,
            }
        )
    return {
        "id": request.id,
        "status": request.status,
        "identity_id": request.identity_id,
        "identity": {
            "id": recipient.id,
            "username": recipient.username,
            "display_name": recipient.display_name,
            "email": recipient.email,
        }
        if recipient
        else None,
        "requested_by_user_id": request.requested_by_user_id,
        "requested_by": requester.username if requester else None,
        "requested_by_identity_id": requester_ident.id if requester_ident else None,
        "on_behalf": request.on_behalf,
        "access_profile_id": request.access_profile_id,
        "access_profile": {
            "id": profile.id,
            "name": profile.name,
            "description": profile.description,
            "source_id": profile.source_id,
            "is_active": profile.is_active,
            "requestable": profile.requestable,
            "approval_route": profile.approval_route,
            "route_other_identity_id": profile.route_other_identity_id,
            "entitlements": [
                {
                    "id": item.id,
                    "name": item.name,
                    "display_name": item.display_name,
                    "is_privileged": item.is_privileged,
                    "entitlement_type": item.entitlement_type,
                    "catalog": summaries[item.id].model_dump() if item.id in summaries else None,
                }
                for item in (profile.entitlements if profile else [])
            ],
        }
        if profile
        else None,
        "source_id": request.source_id,
        "source_name": source.name if source else None,
        "justification": request.justification,
        "starts_at": request.starts_at,
        "expires_at": request.expires_at,
        "approved_at": request.approved_at,
        "decided_at": request.decided_at,
        "closed_at": request.closed_at,
        "created_at": request.created_at,
        "fulfilment_task_id": request.fulfilment_task_id,
        "fulfilment_task": (await task_out(db, task)) if task else None,
        "fulfilment_checklist": (await grant_checklist_out(db, task)) if task else [],
        "cancelled_by_user_id": request.cancelled_by_user_id,
        "policy_flags": request.policy_flags,
        "approvals": approvals,
        "overrides": [await override_out(db, row) for row in await overrides_of(db, request.id)],
        "comments": [
            {
                "id": row.id,
                "author": row.author,
                "author_user_id": row.author_user_id,
                "body": row.body,
                "created_at": row.created_at,
            }
            for row in await comments_of(db, request.id)
        ],
        "timeline": timeline_of(request, task),
    }


def requests_to_csv(rows: list[dict[str, Any]]) -> str:
    """One row per request with its route and decision evidence."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(CSV_COLUMNS)
    for row in rows:
        for key in ("approved_at", "decided_at", "closed_at", "created_at"):
            value = row.get(key)
            if isinstance(value, datetime):
                row[key] = value.isoformat()
        approvals = row.get("approvals") or []
        identity = row.get("identity") or {}
        profile = row.get("access_profile") or {}
        writer.writerow(
            [
                row.get("id", ""),
                row.get("status", ""),
                identity.get("display_name") or identity.get("username", ""),
                identity.get("email", ""),
                row.get("requested_by", ""),
                "yes" if row.get("on_behalf") else "no",
                profile.get("name", ""),
                row.get("source_name", ""),
                row.get("justification") or "",
                " → ".join(item["role"] for item in approvals),
                "; ".join(
                    f"{item.get('assignee_name') or 'Administrators'}={item['status']}"
                    for item in approvals
                ),
                row.get("approved_at", ""),
                row.get("decided_at", ""),
                row.get("closed_at", ""),
                row.get("fulfilment_task_id", ""),
                row.get("created_at", ""),
            ]
        )
    return buffer.getvalue()
