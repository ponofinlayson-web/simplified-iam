"""Approval work queue and the decision endpoints of access requests.

- ``GET /api/requests/approvals/pending`` — the caller's cards (admin: every open row), or
  ``?count_only=true`` for the badge count
- ``POST /api/requests/{id}/decide`` — one approver decides their row (compare-and-set)
- ``POST /api/requests/{id}/reassign`` — move a row to manager / owner / technician / other
- ``POST /api/requests/{id}/cancel`` — recipient / requester while open, admin any time
- ``POST /api/requests/{id}/comments`` — a note by a participant or an administrator
- ``GET  /api/requests/export.csv`` — admin / auditor CSV evidence
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import CurrentUser, WriteUser
from app.db import get_db
from app.models.requests import AccessRequest
from app.routers.request_serializers import pending_card_out
from app.schemas.requests import (
    PendingApprovals,
    RequestCancelIn,
    RequestCommentIn,
    RequestDecideIn,
    RequestReassignIn,
)
from app.services import requests_service as service
from app.services.requests.common import RequestError, participant_identity_ids
from app.services.requests.queries import request_out

router = APIRouter(prefix="/api/requests", tags=["request-approvals"])


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    return (
        forwarded.split(",")[0].strip()
        if forwarded
        else (request.client.host if request.client else "unknown")
    )


async def _load(db: AsyncSession, user: CurrentUser, request_id: int) -> AccessRequest:
    """The request when the caller may act on it (admin, requester, participant)."""
    try:
        row = await service.get_request(db, request_id)
    except RequestError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    if user.role == "admin" or row.requested_by_user_id == user.id:
        return row
    actor_ident = await service.actor_identity_id(db, user)
    if actor_ident is not None and actor_ident in await participant_identity_ids(db, row):
        return row
    raise HTTPException(status_code=403, detail="You cannot act on this access request")


@router.get("/approvals/pending", response_model=PendingApprovals)
async def pending_approvals(
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
    count_only: bool = Query(default=False),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> PendingApprovals:
    """The caller's pending approvals (admin: every open row, or the administrator rows)."""
    actor_ident = await service.actor_identity_id(db, user)
    rows, total = await service.pending_approvals(
        db,
        actor_identity_id=actor_ident,
        is_admin=user.role == "admin",
        limit=limit,
        offset=offset,
    )
    if count_only:
        return PendingApprovals(items=[], total=total)
    return PendingApprovals(
        items=[await pending_card_out(db, approval, request) for approval, request in rows],
        total=total,
    )


def _flat_approval_id(payload: RequestDecideIn | RequestReassignIn) -> int:
    if payload.approval_id is None:
        raise HTTPException(
            status_code=422,
            detail=[{"loc": ["body", "approval_id"], "msg": "Field required", "type": "missing"}],
        )
    return payload.approval_id


async def _decide(
    db: AsyncSession, user: WriteUser, request: Request, request_id: int, approval_id: int, payload
) -> dict:
    row = await _load(db, user, request_id)
    try:
        updated = await service.decide(
            db,
            user,
            row,
            approval_id,
            decision=payload.decision,
            comment=payload.comment,
            ip_address=client_ip(request),
        )
    except RequestError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    await db.commit()
    await db.refresh(updated)
    return await request_out(db, updated)


@router.post("/{request_id}/approvals/{approval_id}/decide", response_model=None)
async def decide_approval(
    request_id: int,
    approval_id: int,
    payload: RequestDecideIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: WriteUser,
) -> dict:
    """Decide one approval row (the actor's own, or any row as admin)."""
    return await _decide(db, user, request, request_id, approval_id, payload)


@router.post("/{request_id}/decide", response_model=None, include_in_schema=False)
async def decide_approval_flat(
    request_id: int,
    payload: RequestDecideIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: WriteUser,
) -> dict:
    """Older shape (``approval_id`` in the body); the UI still posts here."""
    return await _decide(db, user, request, request_id, _flat_approval_id(payload), payload)


async def _reassign(
    db: AsyncSession, user: WriteUser, request: Request, request_id: int, approval_id: int, payload
) -> dict:
    row = await _load(db, user, request_id)
    try:
        await service.reassign_approval(
            db,
            user,
            row,
            approval_id,
            target_role=payload.target_role,
            target_identity_id=payload.target_identity_id,
            reason=payload.reason,
            ip_address=client_ip(request),
        )
    except RequestError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    await db.commit()
    await db.refresh(row)
    return await request_out(db, row)


@router.post("/{request_id}/approvals/{approval_id}/reassign", response_model=None)
async def reassign_approval(
    request_id: int,
    approval_id: int,
    payload: RequestReassignIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: WriteUser,
) -> dict:
    """Move an approval row (never to the recipient or the requester)."""
    return await _reassign(db, user, request, request_id, approval_id, payload)


@router.post("/{request_id}/reassign", response_model=None, include_in_schema=False)
async def reassign_approval_flat(
    request_id: int,
    payload: RequestReassignIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: WriteUser,
) -> dict:
    """Older shape (``approval_id`` in the body); the UI still posts here."""
    return await _reassign(db, user, request, request_id, _flat_approval_id(payload), payload)


@router.post("/{request_id}/cancel", response_model=None)
async def cancel_request(
    request_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: WriteUser,
    payload: RequestCancelIn | None = None,
) -> dict:
    """Cancel the request (recipient / requester while open; admin before fulfilled)."""
    row = await _load(db, user, request_id)
    try:
        await service.cancel_request(
            db,
            user,
            row,
            comment=payload.comment if payload else None,
            ip_address=client_ip(request),
        )
    except RequestError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    await db.commit()
    await db.refresh(row)
    return await request_out(db, row)


@router.post("/{request_id}/comments", response_model=None, status_code=201)
async def add_comment(
    request_id: int,
    payload: RequestCommentIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: WriteUser,
) -> dict:
    """Add a note to the request."""
    row = await _load(db, user, request_id)
    try:
        await service.add_comment(db, user, row, body=payload.body, ip_address=client_ip(request))
    except RequestError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    await db.commit()
    await db.refresh(row)
    return await request_out(db, row)
