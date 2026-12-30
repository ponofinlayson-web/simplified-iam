"""Access request endpoints: list, stats, mine, routing preview, submit, detail.

Read access: administrators and auditors see every request; everybody else sees only the
requests where they are the recipient, the requester or an approver. The decision endpoints
and the CSV export live in :mod:`request_approvals`.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.core.auth import AdminUser, CurrentUser, ReadUser, WriteUser
from app.db import get_db
from app.models.access_profile import AccessProfile
from app.models.identity import Identity
from app.models.requests import AccessRequest
from app.routers.request_serializers import routing_out, row_out
from app.schemas.requests import (
    BulkCreatedOut,
    BulkFailedOut,
    BulkRequestIn,
    BulkRequestOut,
    RequestCreateIn,
    RequestDetailOut,
    RequestList,
    RequestRoutingOut,
    RequestStats,
)
from app.schemas.ui import BulkItemFailed, BulkResult, RequestBulkCancelIn
from app.services import requests_service as service
from app.services.requests.actions import cancel_request_core
from app.services.requests.common import RequestError, participant_identity_ids
from app.services.requests.queries import request_out, requests_to_csv

router = APIRouter(prefix="/api/requests", tags=["requests"])


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    return (
        forwarded.split(",")[0].strip()
        if forwarded
        else (request.client.host if request.client else "unknown")
    )


async def load_visible_request(
    db: AsyncSession, user: CurrentUser, request_id: int
) -> AccessRequest:
    """The request, when the caller may read it (admin / auditor / participant)."""
    try:
        row = await service.get_request(db, request_id)
    except RequestError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    if user.role in ("admin", "auditor"):
        return row
    if row.requested_by_user_id == user.id:
        return row
    actor_ident = await service.actor_identity_id(db, user)
    if actor_ident is not None and actor_ident in await participant_identity_ids(db, row):
        return row
    raise HTTPException(status_code=403, detail="You cannot view this access request")


@router.get("", response_model=RequestList)
async def list_requests(
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
    status: str | None = Query(default=None),
    access_profile_id: int | None = Query(default=None),
    identity_id: int | None = Query(default=None),
    needs_override: bool | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> RequestList:
    """Admin / auditor: every request (optionally filtered); others: their own requests."""
    privileged = user.role in ("admin", "auditor")
    viewer_identity_id = None if privileged else await service.actor_identity_id(db, user)
    rows, total = await service.list_requests(
        db,
        status=status,
        access_profile_id=access_profile_id,
        identity_id=identity_id if privileged else None,
        needs_override=needs_override,
        q=q,
        mine_identity_id=None if privileged else viewer_identity_id,
        mine_user_id=None if privileged else user.id,
        limit=limit,
        offset=offset,
    )
    return RequestList(
        items=[await row_out(db, row, viewer_identity_id=viewer_identity_id) for row in rows],
        total=total,
    )


@router.get("/stats", response_model=RequestStats)
async def request_stats(
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
    identity_id: int | None = Query(default=None),
) -> RequestStats:
    """KPI chips; non-privileged viewers get the counts of their own requests."""
    privileged = user.role in ("admin", "auditor")
    if not privileged:
        identity_id = await service.actor_identity_id(db, user)
    return RequestStats(**await service.stats(db, identity_id=identity_id))


@router.get("/mine", response_model=RequestList)
async def my_requests(
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> RequestList:
    """The caller's own requests (as recipient or requester), newest first."""
    viewer_identity_id = await service.actor_identity_id(db, user)
    rows, total = await service.list_requests(
        db,
        mine_identity_id=viewer_identity_id,
        mine_user_id=user.id,
        limit=limit,
        offset=offset,
    )
    return RequestList(
        items=[await row_out(db, row, viewer_identity_id=viewer_identity_id) for row in rows],
        total=total,
    )


@router.get("/routing", response_model=RequestRoutingOut)
async def routing_preview(
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
    access_profile_id: int = Query(),
    identity_id: int = Query(),
) -> RequestRoutingOut:
    """Who approves this profile for this recipient — every role, locked rows flagged."""
    profile = await db.get(AccessProfile, access_profile_id)
    recipient = await db.get(Identity, identity_id)
    if profile is None or recipient is None:
        raise HTTPException(status_code=404, detail="Access profile or identity not found")
    requester = await service.actor_identity(db, user)
    route = await service.preview_route(
        db,
        profile=profile,
        recipient=recipient,
        requester_identity_id=requester.id if requester else None,
    )
    return RequestRoutingOut(
        **await routing_out(db, route, access_profile_id=profile.id, identity_id=recipient.id)
    )


@router.post("", response_model=RequestDetailOut, status_code=201)
async def create_request(
    payload: RequestCreateIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: WriteUser,
) -> RequestDetailOut:
    """Submit an access request (for oneself, for a report, or for anybody as admin)."""
    try:
        row = await service.create_request(
            db,
            user,
            access_profile_id=payload.access_profile_id,
            identity_id=payload.identity_id,
            justification=payload.justification,
            comment=payload.comment,
            starts_at=payload.starts_at,
            expires_at=payload.expires_at,
            ip_address=client_ip(request),
        )
    except RequestError as exc:
        if exc.violations is not None:
            from fastapi.responses import JSONResponse

            return JSONResponse(
                status_code=exc.status_code,
                content={
                    "detail": exc.detail,
                    "code": exc.code or "policy_violation",
                    "violations": exc.violations,
                },
            )
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    await db.commit()
    await db.refresh(row)
    return RequestDetailOut(**await request_out(db, row))


@router.post("/bulk", response_model=BulkRequestOut, status_code=201)
async def bulk_create_requests(
    payload: BulkRequestIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: WriteUser,
) -> BulkRequestOut:
    """Submit many requests at once; each item runs in its own savepoint (non-atomic)."""
    created: list[BulkCreatedOut] = []
    failed: list[BulkFailedOut] = []
    for index, item in enumerate(payload.items):
        try:
            async with db.begin_nested():
                row = await service.create_request(
                    db,
                    user,
                    access_profile_id=item.access_profile_id,
                    identity_id=item.identity_id,
                    justification=item.justification,
                    comment=item.comment or payload.comment,
                    starts_at=item.starts_at,
                    expires_at=item.expires_at,
                    ip_address=client_ip(request),
                )
            created.append(
                BulkCreatedOut(
                    id=row.id,
                    access_profile_id=row.access_profile_id,
                    identity_id=row.identity_id,
                    status=row.status,
                    starts_at=row.starts_at,
                    expires_at=row.expires_at,
                )
            )
        except RequestError as exc:
            failed.append(BulkFailedOut(index=index, code=exc.code or "invalid", detail=exc.detail))
        except Exception as exc:  # noqa: BLE001 - one bad item never rolls back the others
            failed.append(
                BulkFailedOut(
                    index=index,
                    code="error",
                    detail=str(exc) or exc.__class__.__name__,
                )
            )
    await db.commit()
    return BulkRequestOut(created=created, failed=failed)


@router.post("/bulk-cancel", response_model=BulkResult)
async def bulk_cancel_requests(
    payload: RequestBulkCancelIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> BulkResult:
    """Bulk cancel access requests. Non-atomic: each item runs in its own savepoint and the
    whole batch writes ONE audit entry with the per-item ``{done, failed}`` result."""
    done: list[int] = []
    failed: list[BulkItemFailed] = []
    for request_id in payload.ids:
        try:
            async with db.begin_nested():
                row = await service.get_request(db, request_id)
                await cancel_request_core(db, admin, row, comment=payload.comment)
            done.append(request_id)
        except RequestError as exc:
            failed.append(BulkItemFailed(id=request_id, detail=exc.detail))
        except Exception as exc:  # noqa: BLE001 - one bad item never rolls back the others
            failed.append(BulkItemFailed(id=request_id, detail=str(exc) or exc.__class__.__name__))
    await append_audit(
        db,
        actor=admin.username,
        action="request.bulk_cancel",
        entity_type="access_request",
        entity_id=None,
        details={
            "comment": (payload.comment or "").strip() or None,
            "done": done,
            "failed": [item.model_dump() for item in failed],
        },
        ip_address=client_ip(request),
    )
    await db.commit()
    return BulkResult(done=done, failed=failed)


@router.get("/export.csv", response_model=None)
async def export_csv(
    db: Annotated[AsyncSession, Depends(get_db)],
    user: ReadUser,
    status: str | None = Query(default=None),
    access_profile_id: int | None = Query(default=None),
    identity_id: int | None = Query(default=None),
    q: str | None = Query(default=None),
) -> PlainTextResponse:
    """CSV evidence: one row per request with its route and decision evidence."""
    rows, _total = await service.list_requests(
        db,
        status=status,
        access_profile_id=access_profile_id,
        identity_id=identity_id,
        q=q,
        limit=500,
        offset=0,
    )
    payloads = [await request_out(db, row) for row in rows]
    return PlainTextResponse(
        requests_to_csv(payloads),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="access-requests.csv"'},
    )


@router.get("/{request_id}", response_model=RequestDetailOut)
async def get_request(
    request_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
) -> RequestDetailOut:
    """The request with its approvals, overrides, comments, task and timeline."""
    row = await load_visible_request(db, user, request_id)
    return RequestDetailOut(**await request_out(db, row))
