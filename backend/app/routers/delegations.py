"""Approver delegation endpoints (Phase N): list, create (supersede), cancel.

Read access: administrators and auditors see every delegation; an identity sees their own.
Write access: the delegator themselves (their linked identity) or an administrator — an
auditor is read-only. A new active delegation ends the current active one (supersede).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.core.auth import CurrentUser, WriteUser
from app.db import get_db
from app.models.delegation import ApprovalDelegation
from app.models.identity import Identity
from app.models.mixins import utcnow
from app.schemas.delegation import DelegationCreateIn, DelegationList, DelegationOut
from app.services.requests.common import actor_identity
from app.services.routing import identity_label

router = APIRouter(prefix="/api/delegations", tags=["delegations"])


def _client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else None


def _naive_utc(value: datetime) -> datetime:
    if value.tzinfo is not None:
        value = value.astimezone(UTC).replace(tzinfo=None)
    return value


def _no_crlf(*values: str | None) -> str | None:
    for value in values:
        if value and ("\r" in value or "\n" in value):
            return "Text fields must not contain line breaks"
    return None


async def _out(db: AsyncSession, row: ApprovalDelegation) -> DelegationOut:
    return DelegationOut(
        id=row.id,
        delegator_identity_id=row.delegator_identity_id,
        delegator_name=await identity_label(db, row.delegator_identity_id),
        delegate_identity_id=row.delegate_identity_id,
        delegate_name=await identity_label(db, row.delegate_identity_id),
        starts_at=row.starts_at,
        ends_at=row.ends_at,
        reason=row.reason,
        status=row.status,
        cancelled_by=row.cancelled_by,
        cancelled_at=row.cancelled_at,
        created_by=row.created_by,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


async def _active_identity(db: AsyncSession, identity_id: int) -> Identity | None:
    identity = await db.get(Identity, identity_id)
    if identity is None or not identity.is_active:
        return None
    return identity


@router.get("", response_model=DelegationList)
async def list_delegations(
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
    delegator: int | None = Query(default=None),
    status: str | None = Query(default=None),
    active_only: bool = Query(default=False),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> DelegationList:
    """Admin/auditor: every delegation; an identity: their own. Filterable."""
    privileged = user.role in ("admin", "auditor")
    query = select(ApprovalDelegation)
    count_query = select(func.count()).select_from(ApprovalDelegation)
    if not privileged:
        actor = await actor_identity(db, user)
        query = query.where(ApprovalDelegation.delegator_identity_id == actor.id if actor else -1)
        count_query = count_query.where(
            ApprovalDelegation.delegator_identity_id == actor.id if actor else -1
        )
    else:
        if delegator is not None:
            query = query.where(ApprovalDelegation.delegator_identity_id == delegator)
            count_query = count_query.where(ApprovalDelegation.delegator_identity_id == delegator)
    if status:
        query = query.where(ApprovalDelegation.status == status)
        count_query = count_query.where(ApprovalDelegation.status == status)
    if active_only:
        query = query.where(ApprovalDelegation.status == "active")
        count_query = count_query.where(ApprovalDelegation.status == "active")
    total = int(await db.scalar(count_query) or 0)
    rows = (
        (await db.execute(query.order_by(ApprovalDelegation.id.desc()).limit(limit).offset(offset)))
        .scalars()
        .all()
    )
    return DelegationList(items=[await _out(db, row) for row in rows], total=total)


@router.post("", response_model=DelegationOut, status_code=201)
async def create_delegation(
    payload: DelegationCreateIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: WriteUser,
) -> DelegationOut:
    """Create a delegation; a new active one ends the current active one (supersede)."""
    actor = await actor_identity(db, user)
    is_admin = user.role == "admin"
    if payload.delegator_identity_id is not None:
        if not is_admin and (actor is None or payload.delegator_identity_id != actor.id):
            raise HTTPException(403, "You can only delegate your own approvals")
        delegator_id = payload.delegator_identity_id
    else:
        if actor is None:
            raise HTTPException(
                400,
                "Your login is not linked to an identity, so you cannot delegate approvals. "
                "Ask an administrator to link it.",
            )
        delegator_id = actor.id

    starts_at = _naive_utc(payload.starts_at)
    ends_at = _naive_utc(payload.ends_at)
    if crlf := _no_crlf(payload.reason):
        raise HTTPException(422, crlf)
    if not (payload.reason or "").strip():
        raise HTTPException(422, "A reason is required")
    if ends_at <= starts_at:
        raise HTTPException(422, "Ends must be after the start time")
    if ends_at <= utcnow():
        raise HTTPException(422, "Ends must be in the future")
    if payload.delegate_identity_id == delegator_id:
        raise HTTPException(400, "A delegation must name somebody other than the delegator")
    if await _active_identity(db, payload.delegate_identity_id) is None:
        raise HTTPException(400, "The delegate must be an active identity")
    if await _active_identity(db, delegator_id) is None:
        raise HTTPException(400, "The delegator must be an active identity")

    superseded = await _end_active_delegations(db, delegator_id, actor=user.username)
    row = ApprovalDelegation(
        delegator_identity_id=delegator_id,
        delegate_identity_id=payload.delegate_identity_id,
        starts_at=starts_at,
        ends_at=ends_at,
        reason=payload.reason.strip(),
        status="active",
        created_by=user.username,
    )
    db.add(row)
    await db.flush()
    await append_audit(
        db,
        actor=user.username,
        action="delegation.create",
        entity_type="approval_delegation",
        entity_id=row.id,
        details={
            "delegator_identity_id": delegator_id,
            "delegate_identity_id": payload.delegate_identity_id,
            "starts_at": starts_at.isoformat(),
            "ends_at": ends_at.isoformat(),
            "reason": row.reason,
            "superseded": superseded,
        },
        ip_address=_client_ip(request),
    )
    await db.commit()
    await db.refresh(row)
    return await _out(db, row)


async def _end_active_delegations(db: AsyncSession, delegator_id: int, *, actor: str) -> list[int]:
    """End (supersede) every active delegation of ``delegator_id``; returns the ended ids."""
    rows = (
        (
            await db.execute(
                select(ApprovalDelegation).where(
                    ApprovalDelegation.delegator_identity_id == delegator_id,
                    ApprovalDelegation.status == "active",
                )
            )
        )
        .scalars()
        .all()
    )
    ended: list[int] = []
    for row in rows:
        row.status = "ended"
        row.cancelled_at = utcnow()
        row.cancelled_by = actor
        ended.append(row.id)
        await append_audit(
            db,
            actor=actor,
            action="delegation.superseded",
            entity_type="approval_delegation",
            entity_id=row.id,
            details={"ended_delegation_id": row.id},
        )
    await db.flush()
    return ended


@router.delete("/{delegation_id}", response_model=DelegationOut)
async def cancel_delegation(
    delegation_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: WriteUser,
) -> DelegationOut:
    """Cancel an active delegation (the delegator or an administrator)."""
    row = await db.get(ApprovalDelegation, delegation_id)
    if row is None:
        raise HTTPException(404, "Delegation not found")
    actor = await actor_identity(db, user)
    is_admin = user.role == "admin"
    if not is_admin and (actor is None or row.delegator_identity_id != actor.id):
        raise HTTPException(403, "You can only cancel your own delegations")
    if row.status != "active":
        raise HTTPException(409, "Only an active delegation can be cancelled")
    row.status = "cancelled"
    row.cancelled_by = user.username
    row.cancelled_at = utcnow()
    await append_audit(
        db,
        actor=user.username,
        action="delegation.cancel",
        entity_type="approval_delegation",
        entity_id=row.id,
        details={"delegator_identity_id": row.delegator_identity_id},
        ip_address=_client_ip(request),
    )
    await db.commit()
    await db.refresh(row)
    return await _out(db, row)
