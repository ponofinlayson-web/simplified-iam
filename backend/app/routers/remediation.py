"""Remediation task endpoints: list, detail, done/reassign/cancel, my tasks, CSV export."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.core.auth import AdminUser, CurrentUser
from app.db import get_db
from app.models.campaign import Campaign
from app.models.identity import Identity
from app.models.mixins import utcnow
from app.models.remediation import RemediationTask
from app.schemas.governance import TaskList, TaskNoteIn, TaskOut, TaskReassignIn
from app.services import itsm as itsm_service
from app.services import remediation

router = APIRouter(prefix="/api/remediation", tags=["remediation"])


def _client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else None


async def _actor_identity(db: AsyncSession, user: CurrentUser) -> int | None:
    if user.identity_id is not None:
        return user.identity_id
    identity = await db.scalar(select(Identity).where(Identity.username == user.username))
    return identity.id if identity else None


@router.get("", response_model=TaskList)
async def list_tasks(
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
    status: str | None = Query(default=None),
    kind: str | None = Query(default=None),
    source_id: int | None = Query(default=None),
    assignee: int | None = Query(default=None),
    q: str | None = Query(default=None),
    mine: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> Any:
    mine_id = await _actor_identity(db, user) if mine else None
    if user.role not in ("admin", "auditor"):
        # Non-privileged users only ever see their own tasks.
        mine_id = await _actor_identity(db, user)
    rows, total = await remediation.list_tasks(
        db,
        status=status,
        kind=kind,
        source_id=source_id,
        assignee=assignee,
        q=q,
        mine_identity_id=mine_id,
        limit=limit,
        offset=offset,
    )
    items = [await remediation.task_out(db, row) for row in rows]
    counts = await remediation.task_counts(db)
    if mine_id is not None:
        counts["mine"] = int(
            await db.scalar(
                select(func.count())
                .select_from(RemediationTask)
                .where(RemediationTask.assignee_identity_id == mine_id)
            )
            or 0
        )
    return TaskList(items=items, total=total, counts=counts)


@router.post("/backfill", response_model=dict)
async def backfill(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
    campaign_id: int | None = None,
) -> dict[str, int]:
    result = await remediation.backfill_tasks(db, campaign_id=campaign_id, actor=admin.username)
    await append_audit(
        db,
        actor=admin.username,
        action="remediation.backfill",
        entity_type="remediation_task",
        entity_id=0,
        details={"campaign_id": campaign_id, **result},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return result


@router.get("/export.csv")
async def export_tasks(
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
    status: str | None = Query(default=None),
) -> PlainTextResponse:
    rows, _total = await remediation.list_tasks(db, status=status, limit=5000)
    payload = [await remediation.task_out(db, row) for row in rows]
    csv_text = remediation.tasks_to_csv(payload)
    return PlainTextResponse(csv_text, media_type="text/csv; charset=utf-8")


@router.get("/my", response_model=dict)
async def my_tasks(
    db: Annotated[AsyncSession, Depends(get_db)], user: CurrentUser
) -> dict[str, Any]:
    identity_id = await _actor_identity(db, user)
    data = await remediation.my_tasks(db, identity_id=identity_id)
    tasks = [await remediation.task_out(db, row) for row in data["tasks"]]
    reviews = []
    for item in data["reviews"]:
        campaign = await db.get(Campaign, item.campaign_id)
        reviews.append(
            {
                "id": item.id,
                "campaign_id": item.campaign_id,
                "campaign_name": campaign.name if campaign else None,
                "identity_id": item.identity_id,
                "entitlement_id": item.entitlement_id,
                "reassignment_reason": item.reassignment_reason,
            }
        )
    return {
        "identity_id": identity_id,
        "tasks": tasks,
        "reviews": reviews,
        "locked": await _locked_count(db, identity_id),
    }


async def _locked_count(db: AsyncSession, identity_id: int | None) -> int:
    from app.services.independence import locked_count

    return await locked_count(db, identity_id)


@router.get("/{task_id}", response_model=TaskOut)
async def get_task(
    task_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
) -> Any:
    task = await remediation.get_task(db, task_id)
    return await remediation.task_out(db, task)


@router.post("/{task_id}/external-sync", response_model=TaskOut)
async def external_sync(
    task_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
) -> Any:
    """Phase Q: push this task to the ITSM system now (admin) and refresh its external status."""
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Insufficient permissions")
    task = await _load(db, task_id)
    config = await itsm_service.resolve_config(db)
    if config is None:
        raise HTTPException(status_code=409, detail="No enabled ITSM connection")
    forwarded = request.headers.get("x-forwarded-for")
    if task.status == "open" and not task.external_ref:
        await itsm_service.enqueue_for_task(db, task, "create")
        detail = await remediation.task_out(db, task)
        await append_audit(
            db,
            actor=user.username,
            action="remediation.external_synced",
            entity_type="remediation_task",
            entity_id=task.id,
            details={"operation": "create", "queued": True},
            ip_address=forwarded.split(",")[0].strip() if forwarded else None,
        )
        await db.commit()
        return detail
    if task.status in ("done", "cancelled") and task.external_ref:
        await itsm_service.enqueue_for_task(db, task, "close")
        await append_audit(
            db,
            actor=user.username,
            action="remediation.external_synced",
            entity_type="remediation_task",
            entity_id=task.id,
            details={"operation": "close", "queued": True},
            ip_address=forwarded.split(",")[0].strip() if forwarded else None,
        )
        await db.commit()
        return await remediation.task_out(db, task)
    # An open task already linked: refresh the remote status instead of opening another ticket.
    status, error = await itsm_service.pull_status(config, task.external_ref or "")
    if status is not None:
        task.external_status = status
        task.external_synced_at = utcnow()
    await append_audit(
        db,
        actor=user.username,
        action="remediation.external_synced",
        entity_type="remediation_task",
        entity_id=task.id,
        details={"operation": "status", "status": status, "error": error},
        ip_address=forwarded.split(",")[0].strip() if forwarded else None,
    )
    await db.commit()
    return await remediation.task_out(db, task)


@router.post("/{task_id}/done", response_model=TaskOut)
async def mark_done(
    task_id: int,
    payload: TaskNoteIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
) -> Any:
    task = await _load(db, task_id)
    task = await remediation.mark_done(
        db,
        task,
        note=payload.note,
        actor=user.username,
        actor_identity_id=await _actor_identity(db, user),
        is_admin=user.role == "admin",
    )
    await db.commit()
    return await remediation.task_out(db, task)


@router.post("/{task_id}/reassign", response_model=TaskOut)
async def reassign_task(
    task_id: int,
    payload: TaskReassignIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
) -> Any:
    task = await _load(db, task_id)
    task = await remediation.reassign_task(
        db,
        task,
        target_role=payload.target_role,
        target_identity_id=payload.target_identity_id,
        reason=payload.reason,
        actor=user.username,
        actor_identity_id=await _actor_identity(db, user),
        is_admin=user.role == "admin",
    )
    await db.commit()
    return await remediation.task_out(db, task)


@router.post("/{task_id}/cancel", response_model=TaskOut)
async def cancel_task(
    task_id: int,
    payload: TaskNoteIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> Any:
    task = await _load(db, task_id)
    task = await remediation.cancel_task(
        db,
        task,
        note=payload.note,
        actor=admin.username,
        is_admin=True,
    )
    await db.commit()
    return await remediation.task_out(db, task)


async def _load(db: AsyncSession, task_id: int) -> RemediationTask:
    return await remediation.get_task(db, task_id)
