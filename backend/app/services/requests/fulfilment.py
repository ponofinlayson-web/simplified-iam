"""Fulfilment: an approved request becomes a grant task; the task closes the request.

The grant task uses Run 1's remediation-task mechanics (one owner, a note, reminders,
reassignment, admin cancel). It is closed **by hand** (technician / administrator marks it done;
the recipient is refused like any self-remediation) or **detected by the sync-end hook**, when the
recipient's accounts hold every entitlement of the profile.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.models.identity import Identity
from app.models.mixins import utcnow
from app.models.remediation import RemediationTask
from app.models.requests import AccessRequest
from app.models.source import DataSource
from app.models.user import User
from app.services.policies import close_all_for_reference
from app.services.requests.common import (
    RequestError,
    actor_identity,
    identity_holds_all,
    name_of,
    profile_of,
)
from app.services.requests.notifications import notify_fulfilment, notify_outcome
from app.services.requests.routing import RouteStep, dedupe_assignees, resolve_request_route
from app.services.routing import load_routing_settings


async def open_grant_task(
    db: AsyncSession, request: AccessRequest, *, actor: str, ip_address: str | None = None
) -> RemediationTask:
    """Open (idempotently) the grant task for an approved request."""
    existing = await db.scalar(
        select(RemediationTask).where(RemediationTask.access_request_id == request.id)
    )
    if existing is not None:
        return existing
    settings = await load_routing_settings(db)
    profile = await profile_of(db, request)
    recipient = await db.get(Identity, request.identity_id)
    source = await db.get(DataSource, request.source_id)
    route = await resolve_request_route(
        db,
        list(settings.default_fulfilment_route or []),
        identity=recipient,
        source=source,
        settings=settings,
        exclude_identity_ids={recipient.id},
    )
    steps = dedupe_assignees(route.steps)
    # A task has one owner: the first unlocked step of the fulfilment route wins.
    step = next((item for item in steps if not item.locked), None) or RouteStep(
        role="administrator", assignee_identity_id=None
    )
    checklist = [
        {
            "id": item.id,
            "name": item.name,
            "display_name": item.display_name,
            "is_privileged": item.is_privileged,
            "entitlement_type": item.entitlement_type,
        }
        for item in profile.entitlements
    ]
    task = RemediationTask(
        kind="grant",
        access_request_id=request.id,
        identity_id=request.identity_id,
        entitlement_id=checklist[0]["id"] if checklist else None,
        entitlements_json=checklist,
        source_id=request.source_id,
        assignee_identity_id=step.assignee_identity_id,
        route_used={**route.as_dict(), "assignee_identity_id": step.assignee_identity_id},
        status="open",
        decided_by=actor,
        decided_at=utcnow(),
        decided_comment=request.justification,
        verification="pending",
    )
    try:
        async with db.begin_nested():
            db.add(task)
            await db.flush()
    except IntegrityError:
        # A concurrent sweep (scheduler vs on-demand) won the fire-once race: reuse its task.
        existing = await db.scalar(
            select(RemediationTask).where(RemediationTask.access_request_id == request.id)
        )
        if existing is not None:
            return existing
        raise
    request.fulfilment_task_id = task.id
    await append_audit(
        db,
        actor=actor,
        action="remediation.open",
        entity_type="remediation_task",
        entity_id=task.id,
        details={
            "kind": "grant",
            "access_request_id": request.id,
            "identity_id": request.identity_id,
            "source_id": request.source_id,
            "route_used": route.as_dict(),
            "assignee_identity_id": step.assignee_identity_id,
            "entitlements": [item["name"] for item in checklist],
        },
        ip_address=ip_address,
    )
    await notify_fulfilment(db, task, request)
    return task


async def fulfil_from_task(
    db: AsyncSession, task: RemediationTask, *, actor: str, outcome: str
) -> AccessRequest | None:
    """The grant task was marked done or cancelled by hand → the request follows."""
    if task.access_request_id is None:
        return None
    request = await db.get(AccessRequest, task.access_request_id)
    if request is None or request.status == "fulfilled":
        return request
    if outcome not in ("done", "cancelled"):
        return request
    request.status = "fulfilled" if outcome == "done" else "cancelled"
    request.closed_at = utcnow()
    request.decided_at = request.decided_at or utcnow()
    await append_audit(
        db,
        actor=actor,
        action="request.fulfilled" if outcome == "done" else "request.cancel",
        entity_type="access_request",
        entity_id=request.id,
        details={"task_id": task.id, "by": "hand"},
    )
    for reference_type, reference_id in (
        ("access_request", request.id),
        ("remediation_task", task.id),
    ):
        await close_all_for_reference(db, reference_type=reference_type, reference_id=reference_id)
    await notify_outcome(
        db,
        request,
        event_key="request_fulfilled" if outcome == "done" else "request_cancelled",
    )
    await db.flush()
    return request


async def detect_fulfilment_after_sync(
    db: AsyncSession, source_id: int, *, actor: str = "system"
) -> dict[str, int]:
    """Sync-end hook: a grant task whose recipient now holds every entitlement is fulfilled.

    A partial hold leaves the task untouched (the technician is still working on it).
    """
    tasks = (
        (
            await db.execute(
                select(RemediationTask).where(
                    RemediationTask.kind == "grant",
                    RemediationTask.source_id == source_id,
                    RemediationTask.status == "open",
                )
            )
        )
        .scalars()
        .all()
    )
    result = {"fulfilled": 0, "checked": 0}
    for task in tasks:
        result["checked"] += 1
        ids = [
            int(item["id"])
            for item in (task.entitlements_json or [])
            if isinstance(item, dict) and item.get("id") is not None
        ]
        if not ids or not await identity_holds_all(db, task.identity_id, ids, source_id=source_id):
            continue
        task.status = "detected"
        task.detected_at = utcnow()
        task.verification = "granted"
        request = await db.get(AccessRequest, task.access_request_id or 0)
        if request is None:
            continue
        request.status = "fulfilled"
        request.closed_at = utcnow()
        request.decided_at = request.decided_at or utcnow()
        result["fulfilled"] += 1
        await append_audit(
            db,
            actor=actor,
            action="request.fulfilled",
            entity_type="access_request",
            entity_id=request.id,
            details={"task_id": task.id, "by": "sync", "source_id": source_id},
        )
        await close_all_for_reference(db, reference_type="remediation_task", reference_id=task.id)
        await close_all_for_reference(db, reference_type="access_request", reference_id=request.id)
        await notify_outcome(db, request, event_key="request_fulfilled")
    await db.flush()
    return result


async def ensure_recipient_may_not_close(
    db: AsyncSession, task: RemediationTask, *, user: User
) -> None:
    """The recipient never closes their own grant — they would be granting themselves access."""
    if task.kind != "grant":
        return
    actor = await actor_identity(db, user)
    if actor is not None and actor.id == task.identity_id:
        raise RequestError(
            403,
            "You cannot mark your own access as granted: request an override or reassign the task.",
            code="self_remediation_requires_override",
        )


async def grant_checklist_out(db: AsyncSession, task: RemediationTask) -> list[dict[str, Any]]:
    """The checklist with the recipient's current hold state (what the technician must add)."""
    request = (
        await db.get(AccessRequest, task.access_request_id) if task.access_request_id else None
    )
    rows: list[dict[str, Any]] = []
    for item in task.entitlements_json or []:
        if not isinstance(item, dict):
            continue
        entitlement_id = item.get("id")
        held = (
            await identity_holds_all(
                db, task.identity_id, [int(entitlement_id)], source_id=task.source_id
            )
            if entitlement_id is not None
            else False
        )
        rows.append({**item, "held": held})
    recipient = await db.get(Identity, task.identity_id)
    return [{**row, "identity_name": name_of(recipient)} for row in rows] if request else rows
