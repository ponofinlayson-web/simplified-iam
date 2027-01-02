"""Remediation tasks: every revoke becomes work for a technician, verified by the next sync.

No write-back anywhere: Simplified-IAM records *what must be removed* and *who was asked*,
and verifies the outcome by reading the source again. The lifecycle is

    open ──(technician: done, note required)──▶ done ──(sync still sees it)──▶ done/still_present
      └──(sync no longer sees it)──▶ detected
      └──(admin: cancel, note required)──▶ cancelled
"""

from __future__ import annotations

import csv
import io
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.models.account import Account
from app.models.campaign import Campaign, CampaignItem
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.models.mixins import utcnow
from app.models.remediation import RemediationTask
from app.models.source import DataSource
from app.models.user import User
from app.services.campaign_errors import CampaignError
from app.services.policies import action_link, close_all_for_reference
from app.services.routing import (
    DEFAULT_REVOKE_ROUTE,
    RouteResolution,
    load_routing_settings,
    resolve_for_item,
)

logger = logging.getLogger("simplified-iam.remediation")

TASK_STATUSES = ("open", "done", "detected", "cancelled")
CSV_COLUMNS = (
    "id",
    "status",
    "kind",
    "identity",
    "source",
    "entitlement",
    "entitlement_type",
    "accounts",
    "assignee",
    "route",
    "decided_by",
    "decided_at",
    "decided_comment",
    "done_by",
    "done_at",
    "done_note",
    "detected_at",
    "verification",
    "campaign",
    "opened_at",
)

SELF_REMEDIATION_CODE = "self_remediation_requires_override"


class RemediationError(CampaignError):
    """A remediation rule violation (same {detail} mapping as campaign errors)."""

    def __init__(self, status_code: int, detail: str, *, code: str | None = None) -> None:
        super().__init__(status_code, detail, code=code)


OPEN_STATUSES = ("open", "detected")


async def open_task_counts(db: AsyncSession, identity_ids: list[int]) -> dict[int, int]:
    """Open (not done / cancelled) remediation tasks per assignee."""
    if not identity_ids:
        return {}
    rows = await db.execute(
        select(RemediationTask.assignee_identity_id, func.count())
        .where(
            RemediationTask.assignee_identity_id.in_(identity_ids),
            RemediationTask.status.in_(OPEN_STATUSES),
        )
        .group_by(RemediationTask.assignee_identity_id)
    )
    return {identity_id: int(count) for identity_id, count in rows.all()}


def open_task_cap(db: AsyncSession, maximum: int) -> Callable[[int], Awaitable[bool]]:
    """An ``at_capacity`` predicate: the assignee already holds ``maximum`` open tasks."""

    async def at_capacity(identity_id: int) -> bool:
        counts = await open_task_counts(db, [identity_id])
        return counts.get(identity_id, 0) >= maximum

    return at_capacity


async def account_holds(
    db: AsyncSession, identity_id: int, entitlement_id: int, *, source_id: int | None = None
) -> bool:
    """True while any account of the identity still holds the entitlement."""
    query = (
        select(func.count())
        .select_from(Account)
        .join(Account.entitlements)
        .where(Account.identity_id == identity_id, Entitlement.id == entitlement_id)
    )
    if source_id is not None:
        query = query.where(Account.source_id == source_id)
    return int(await db.scalar(query) or 0) > 0


async def identity_holds_any(
    db: AsyncSession, identity_id: int, *, source_id: int | None = None
) -> bool:
    """True while the identity holds any entitlement on the source (used for leaver removal)."""
    query = (
        select(func.count())
        .select_from(Account)
        .join(Account.entitlements)
        .where(Account.identity_id == identity_id)
    )
    if source_id is not None:
        query = query.where(Account.source_id == source_id)
    return int(await db.scalar(query) or 0) > 0


async def open_task_for_item(
    db: AsyncSession,
    campaign: Campaign,
    item: CampaignItem,
    *,
    actor: str,
    now: datetime | None = None,
) -> RemediationTask | None:
    """Open the remediation task for a revoked item (one per item; idempotent)."""
    moment = now or utcnow()
    existing = await db.scalar(
        select(RemediationTask).where(RemediationTask.campaign_item_id == item.id)
    )
    if existing is not None:
        return existing
    identity = await db.get(Identity, item.identity_id)
    entitlement = await db.get(Entitlement, item.entitlement_id)
    source = await db.get(DataSource, entitlement.source_id) if entitlement else None
    settings = await load_routing_settings(db)
    settings_route = campaign.revoke_route or settings.default_revoke_route or DEFAULT_REVOKE_ROUTE
    resolution: RouteResolution = await resolve_for_item(
        db,
        settings_route,
        identity=identity,
        source=source,
        exclude_identity_id=item.identity_id,
        other_identity_id=campaign.route_other_identity_id,
        at_capacity=open_task_cap(db, settings.max_open_per_identity),
    )
    task = RemediationTask(
        kind="remove",
        campaign_id=campaign.id,
        campaign_item_id=item.id,
        identity_id=item.identity_id,
        entitlement_id=item.entitlement_id,
        source_id=entitlement.source_id if entitlement else None,
        assignee_identity_id=resolution.identity_id,
        route_used=resolution.as_dict(),
        status="open",
        decided_by=item.decided_by,
        decided_at=item.decided_at or moment,
        decided_comment=item.comment,
        verification="pending",
    )
    db.add(task)
    await db.flush()
    await append_audit(
        db,
        actor=actor,
        action="remediation.open",
        entity_type="remediation_task",
        entity_id=task.id,
        details={
            "campaign_id": campaign.id,
            "campaign_item_id": item.id,
            "identity_id": item.identity_id,
            "entitlement_id": item.entitlement_id,
            "route_used": resolution.as_dict(),
            "assignee_identity_id": resolution.identity_id,
        },
        ip_address=None,
    )
    await _notify_task(db, task, campaign=campaign, actor=actor)
    # Phase Q (additive): queue the outbound ITSM ticket when the integration is on.
    from app.services.itsm import enqueue_for_task

    await enqueue_for_task(db, task, "create")
    return task


async def _notify_task(
    db: AsyncSession, task: RemediationTask, *, campaign: Campaign | None, actor: str
) -> None:
    """Notify the assignee (mail + in-app) with the link to the task page."""
    from app.services.policies import notify_event

    identity = await db.get(Identity, task.identity_id)
    entitlement = await db.get(Entitlement, task.entitlement_id) if task.entitlement_id else None
    source = await db.get(DataSource, task.source_id) if task.source_id else None
    assignee = (
        await db.get(Identity, task.assignee_identity_id) if task.assignee_identity_id else None
    )
    context = {
        "app_name": "Simplified-IAM",
        "identity_name": (identity.display_name or identity.username) if identity else "",
        "item_name": entitlement.name if entitlement else "",
        "source_name": source.name if source else "",
        "campaign_name": campaign.name if campaign else "",
        "due_date": "—",
        "pending_count": 1,
        "reason": task.decided_comment or "",
    }
    if task.assignee_identity_id is None:
        # Any administrator: every admin's login is told now and tracked for the scan.
        from app.services.policies import admins

        for admin in await admins(db):
            await notify_event(
                db,
                event_key="remediation_open",
                reference_type="remediation_task",
                reference_id=task.id,
                recipient_identity=None,
                context=context,
                link=action_link("remediation_task", task.id),
                dedupe_extra=f"open-{admin.id}",
                recipient_user=admin,
            )
        return
    await notify_event(
        db,
        event_key="remediation_open",
        reference_type="remediation_task",
        reference_id=task.id,
        recipient_identity=assignee,
        context=context,
        link=action_link("remediation_task", task.id),
        dedupe_extra="open",
    )


async def backfill_tasks(
    db: AsyncSession, *, campaign_id: int | None, actor: str
) -> dict[str, int]:
    """Open tasks for revoked items of past campaigns that have none (idempotent)."""
    query = select(CampaignItem).where(CampaignItem.decision == "revoked")
    if campaign_id is not None:
        query = query.where(CampaignItem.campaign_id == campaign_id)
    items = (await db.execute(query)).scalars().all()
    existing_ids = set(
        (
            await db.execute(
                select(RemediationTask.campaign_item_id).where(
                    RemediationTask.campaign_item_id.is_not(None)
                )
            )
        ).scalars()
    )
    opened = 0
    for item in items:
        if item.id in existing_ids:
            continue
        campaign = await db.get(Campaign, item.campaign_id)
        if campaign is None:
            continue
        await open_task_for_item(db, campaign, item, actor=actor)
        opened += 1
    await db.flush()
    return {"opened": opened, "scanned": len(items)}


async def get_task(db: AsyncSession, task_id: int) -> RemediationTask:
    task = await db.get(RemediationTask, task_id)
    if task is None:
        raise RemediationError(404, "Remediation task not found")
    return task


def can_act(task: RemediationTask, *, user_identity_id: int | None, is_admin: bool) -> bool:
    """The assignee, or an administrator, may act on a task."""
    if is_admin:
        return True
    return task.assignee_identity_id is not None and task.assignee_identity_id == user_identity_id


async def mark_done(
    db: AsyncSession,
    task: RemediationTask,
    *,
    note: str,
    actor: str,
    actor_identity_id: int | None,
    is_admin: bool,
) -> RemediationTask:
    """Technician marks the access removed. Refused when the actor is the identity."""
    if task.status not in ("open", "done"):
        raise RemediationError(409, f"Cannot mark a {task.status} task done")
    if not (note or "").strip():
        raise RemediationError(400, "A note is required to mark access removed")
    if actor_identity_id is not None and actor_identity_id == task.identity_id:
        raise RemediationError(
            403,
            "You cannot remediate access you hold yourself: request an override or reassign "
            "the task.",
            code=SELF_REMEDIATION_CODE,
        )
    if not can_act(task, user_identity_id=actor_identity_id, is_admin=is_admin):
        raise RemediationError(403, "You are not the assignee for this task")
    task.status = "done"
    task.done_by = actor
    task.done_at = utcnow()
    task.done_note = note.strip()
    task.verification = "pending"
    await db.flush()
    await append_audit(
        db,
        actor=actor,
        action="remediation.done",
        entity_type="remediation_task",
        entity_id=task.id,
        details={"note": task.done_note, "identity_id": task.identity_id},
        ip_address=None,
    )
    await close_all_for_reference(db, reference_type="remediation_task", reference_id=task.id)
    if task.kind == "grant" and task.access_request_id is not None:
        from app.services.requests.fulfilment import fulfil_from_task

        await fulfil_from_task(db, task, actor=actor, outcome="done")
    from app.services.itsm import enqueue_for_task

    await enqueue_for_task(db, task, "close")
    return task


async def reassign_task(
    db: AsyncSession,
    task: RemediationTask,
    *,
    target_role: str,
    target_identity_id: int | None,
    reason: str,
    actor: str,
    actor_identity_id: int | None,
    is_admin: bool,
) -> RemediationTask:
    """Reassign a task to manager / source owner / technician / other — never the identity."""
    if not (reason or "").strip():
        raise RemediationError(400, "A reason is required to reassign a task")
    if not can_act(task, user_identity_id=actor_identity_id, is_admin=is_admin):
        raise RemediationError(403, "You are not the assignee for this task")
    identity = await db.get(Identity, task.identity_id)
    source = await db.get(DataSource, task.source_id) if task.source_id else None
    if target_role == "other":
        if target_identity_id is None:
            raise RemediationError(400, "Pick an identity for 'other'")
        other = await db.get(Identity, target_identity_id)
        if other is None:
            raise RemediationError(422, "That identity does not exist")
        if other.id == task.identity_id:
            raise RemediationError(
                400, "A task cannot be assigned to the person whose access it removes"
            )
    previous = task.assignee_identity_id
    resolution = await resolve_for_item(
        db,
        [target_role],
        identity=identity,
        source=source,
        exclude_identity_id=task.identity_id,
        other_identity_id=target_identity_id,
    )
    if not resolution.found:
        raise RemediationError(400, "Nobody matches that role for this task")
    if resolution.identity_id == task.identity_id:
        raise RemediationError(
            400, "A task cannot be assigned to the person whose access it removes"
        )
    if resolution.identity_id is not None:
        settings = await load_routing_settings(db)
        counts = await open_task_counts(db, [resolution.identity_id])
        if counts.get(resolution.identity_id, 0) >= settings.max_open_per_identity:
            raise RemediationError(
                400,
                "That person already has the maximum number of open tasks; "
                "pick somebody else or raise the limit in Settings → Routing",
                code="assignee_at_capacity",
            )
    task.assignee_identity_id = resolution.identity_id
    task.route_used = {
        **(task.route_used or {}),
        "reassigned": resolution.as_dict(),
        "reason": reason.strip(),
    }
    await db.flush()
    await append_audit(
        db,
        actor=actor,
        action="remediation.reassign",
        entity_type="remediation_task",
        entity_id=task.id,
        details={
            "from_identity_id": previous,
            "to_identity_id": task.assignee_identity_id,
            "to_role": resolution.role,
            "reason": reason.strip(),
        },
        ip_address=None,
    )
    await _notify_task(db, task, campaign=None, actor=actor)
    return task


async def cancel_task(
    db: AsyncSession,
    task: RemediationTask,
    *,
    note: str,
    actor: str,
    is_admin: bool,
) -> RemediationTask:
    """Administrator cancels a task (note required)."""
    if not is_admin:
        raise RemediationError(403, "Only an administrator can cancel a task")
    if task.status not in ("open", "done"):
        raise RemediationError(409, f"Cannot cancel a {task.status} task")
    if not (note or "").strip():
        raise RemediationError(400, "A note is required to cancel a task")
    task.status = "cancelled"
    task.cancelled_by = actor
    task.cancelled_at = utcnow()
    task.cancel_note = note.strip()
    await db.flush()
    await append_audit(
        db,
        actor=actor,
        action="remediation.cancel",
        entity_type="remediation_task",
        entity_id=task.id,
        details={"note": task.cancel_note},
        ip_address=None,
    )
    await close_all_for_reference(db, reference_type="remediation_task", reference_id=task.id)
    if task.kind == "grant" and task.access_request_id is not None:
        from app.services.requests.fulfilment import fulfil_from_task

        await fulfil_from_task(db, task, actor=actor, outcome="cancelled")
    from app.services.itsm import enqueue_for_task

    await enqueue_for_task(db, task, "close")
    return task


async def _notify_verification(db: AsyncSession, task: RemediationTask, *, event_key: str) -> None:
    """Tell the assignee (mail + in-app) that a sync verified or flagged the task."""
    from app.services.policies import notify_event

    identity = await db.get(Identity, task.identity_id)
    entitlement = await db.get(Entitlement, task.entitlement_id)
    source = await db.get(DataSource, task.source_id) if task.source_id else None
    assignee = (
        await db.get(Identity, task.assignee_identity_id) if task.assignee_identity_id else None
    )
    if assignee is None:
        # Nobody to tell: any administrator is notified by the policy scan (fallback route).
        return
    await notify_event(
        db,
        event_key=event_key,
        reference_type="remediation_task",
        reference_id=task.id,
        recipient_identity=assignee,
        context={
            "app_name": "Simplified-IAM",
            "identity_name": (identity.display_name or identity.username) if identity else "",
            "item_name": entitlement.name if entitlement else "",
            "source_name": source.name if source else "",
            "campaign_name": "",
            "due_date": "—",
            "pending_count": 1,
            "reason": task.done_note or "",
        },
        link=action_link("remediation_task", task.id),
        track=False,
    )


async def verify_after_sync(
    db: AsyncSession, source_id: int, *, actor: str = "system"
) -> dict[str, int]:
    """The sync-end hook: detect removed access, flag access that is still present.

    Phase H run 2: a ``grant`` task is detected when the recipient now holds every entitlement
    of its checklist (the mirror image of a ``remove`` task's "no longer holds").
    """
    from app.services.requests.fulfilment import detect_fulfilment_after_sync

    grant_result = await detect_fulfilment_after_sync(db, source_id, actor=actor)
    moment = utcnow()
    open_tasks = (
        (
            await db.execute(
                select(RemediationTask).where(
                    RemediationTask.source_id == source_id,
                    RemediationTask.status.in_(("open", "done")),
                )
            )
        )
        .scalars()
        .all()
    )
    result = {"detected": grant_result["fulfilled"], "still_present": 0}
    for task in open_tasks:
        if task.kind in ("grant", "review"):
            # ``review`` tasks are closed by hand by the reviewer (they name no entitlement).
            continue
        task.last_verified_at = moment
        if task.entitlement_id is None:
            # A ``remove`` task with no named entitlement (a leaver's "remove access"): detected
            # when the identity no longer holds any account on the source.
            still = await identity_holds_any(db, task.identity_id, source_id=source_id)
        else:
            still = await account_holds(
                db, task.identity_id, task.entitlement_id, source_id=source_id
            )
        if task.status == "open" and not still:
            task.status = "detected"
            task.detected_at = moment
            task.verification = "removed"
            result["detected"] += 1
            await append_audit(
                db,
                actor=actor,
                action="remediation.detected",
                entity_type="remediation_task",
                entity_id=task.id,
                details={"source_id": source_id, "identity_id": task.identity_id},
                ip_address=None,
            )
            await close_all_for_reference(
                db, reference_type="remediation_task", reference_id=task.id
            )
            await _notify_verification(db, task, event_key="remediation_detected")
        elif task.status == "done" and still:
            task.verification = "still_present"
            result["still_present"] += 1
            await append_audit(
                db,
                actor=actor,
                action="remediation.still_present",
                entity_type="remediation_task",
                entity_id=task.id,
                details={
                    "source_id": source_id,
                    "identity_id": task.identity_id,
                    "done_by": task.done_by,
                    "done_at": task.done_at.isoformat() if task.done_at else None,
                },
                ip_address=None,
            )
            await _notify_verification(db, task, event_key="remediation_still_present")
        elif task.status == "done" and not still:
            task.verification = "removed"
    await db.flush()
    return result


async def task_out(db: AsyncSession, task: RemediationTask) -> dict[str, Any]:
    """Serialise a task with identity, entitlement, source, assignee and account details."""
    identity = await db.get(Identity, task.identity_id)
    entitlement = await db.get(Entitlement, task.entitlement_id)
    source = await db.get(DataSource, task.source_id) if task.source_id else None
    assignee = (
        await db.get(Identity, task.assignee_identity_id) if task.assignee_identity_id else None
    )
    campaign = await db.get(Campaign, task.campaign_id) if task.campaign_id else None
    accounts = (
        (
            await db.execute(
                select(Account).where(
                    Account.identity_id == task.identity_id,
                    Account.source_id == task.source_id if task.source_id else True,
                )
            )
        )
        .scalars()
        .all()
    )
    account_source_ids = {account.source_id for account in accounts}
    account_sources = (
        {
            row.id: row.name
            for row in (
                await db.execute(select(DataSource).where(DataSource.id.in_(account_source_ids)))
            ).scalars()
        }
        if account_source_ids
        else {}
    )
    return {
        "id": task.id,
        "kind": task.kind,
        "status": task.status,
        "verification": task.verification,
        "access_request_id": task.access_request_id,
        "entitlements": list(task.entitlements_json or []),
        "campaign_id": task.campaign_id,
        "campaign_name": campaign.name if campaign else None,
        "campaign_item_id": task.campaign_item_id,
        "identity_id": task.identity_id,
        "identity_name": (identity.display_name or identity.username) if identity else None,
        "identity_username": identity.username if identity else None,
        "identity_email": identity.email if identity else None,
        "entitlement_id": task.entitlement_id,
        "entitlement_name": entitlement.name if entitlement else None,
        "entitlement_type": entitlement.entitlement_type if entitlement else None,
        "entitlement_display_name": entitlement.display_name if entitlement else None,
        "entitlement_attributes": dict(entitlement.attributes or {}) if entitlement else {},
        "source_id": task.source_id,
        "source_name": source.name if source else None,
        "source_type": source.source_type if source else None,
        "assignee_identity_id": task.assignee_identity_id,
        "assignee_name": (assignee.display_name or assignee.username) if assignee else None,
        "route_used": dict(task.route_used or {}),
        "decided_by": task.decided_by,
        "decided_at": task.decided_at,
        "decided_comment": task.decided_comment,
        "done_by": task.done_by,
        "done_at": task.done_at,
        "done_note": task.done_note,
        "detected_at": task.detected_at,
        "cancelled_by": task.cancelled_by,
        "cancelled_at": task.cancelled_at,
        "cancel_note": task.cancel_note,
        "last_verified_at": task.last_verified_at,
        "created_at": task.created_at,
        "updated_at": task.updated_at,
        "external_system": task.external_system,
        "external_ref": task.external_ref,
        "external_status": task.external_status,
        "external_url": task.external_url,
        "external_synced_at": task.external_synced_at,
        "accounts": [
            {
                "id": account.id,
                "native_id": account.native_id,
                "account_name": account.account_name,
                "display_name": account.display_name,
                "email": account.email,
                "source_id": account.source_id,
                "source_name": account_sources.get(account.source_id),
                "attributes": dict(account.attributes or {}),
            }
            for account in accounts
        ],
    }


async def task_counts(
    db: AsyncSession, *, assignee_identity_id: int | None = None
) -> dict[str, int]:
    """Counts per status for the stat chips."""
    query = select(RemediationTask.status, func.count())
    if assignee_identity_id is not None:
        query = query.where(RemediationTask.assignee_identity_id == assignee_identity_id)
    rows = (await db.execute(query.group_by(RemediationTask.status))).all()
    counts = {status: 0 for status in TASK_STATUSES}
    for status, count in rows:
        counts[status] = int(count)
    counts["still_present"] = int(
        await db.scalar(
            select(func.count())
            .select_from(RemediationTask)
            .where(RemediationTask.verification == "still_present")
        )
        or 0
    )
    return counts


async def overdue_count(
    db: AsyncSession, *, older_than: timedelta, assignee_identity_id: int | None = None
) -> int:
    """Open tasks older than the policy's first escalation window."""
    cutoff = utcnow() - older_than
    query = (
        select(func.count())
        .select_from(RemediationTask)
        .where(RemediationTask.status == "open", RemediationTask.created_at < cutoff)
    )
    if assignee_identity_id is not None:
        query = query.where(RemediationTask.assignee_identity_id == assignee_identity_id)
    return int(await db.scalar(query) or 0)


async def list_tasks(
    db: AsyncSession,
    *,
    status: str | None = None,
    kind: str | None = None,
    source_id: int | None = None,
    assignee: int | None = None,
    q: str | None = None,
    mine_identity_id: int | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[RemediationTask], int]:
    """Filtered list; ``mine_identity_id`` restricts to the caller's own tasks."""
    query = select(RemediationTask)
    count_query = select(func.count()).select_from(RemediationTask)
    for clause in (
        (status is not None, RemediationTask.status == status if status else None),
        (kind is not None, RemediationTask.kind == kind if kind else None),
        (source_id is not None, RemediationTask.source_id == source_id if source_id else None),
        (
            assignee is not None,
            RemediationTask.assignee_identity_id == assignee if assignee is not None else None,
        ),
    ):
        apply, condition = clause
        if apply and condition is not None:
            query = query.where(condition)
            count_query = count_query.where(condition)
    if mine_identity_id is not None:
        query = query.where(RemediationTask.assignee_identity_id == mine_identity_id)
        count_query = count_query.where(RemediationTask.assignee_identity_id == mine_identity_id)
    if q:
        rows = (
            await db.execute(
                select(Identity.id).where(
                    Identity.username.ilike(f"%{q}%")
                    | Identity.display_name.ilike(f"%{q}%")
                    | Identity.email.ilike(f"%{q}%")
                )
            )
        ).scalars()
        ids = list(rows)
        query = query.where(RemediationTask.identity_id.in_(ids) if ids else False)  # noqa: E712
        count_query = count_query.where(
            RemediationTask.identity_id.in_(ids) if ids else False  # noqa: E712
        )
    total = int(await db.scalar(count_query) or 0)
    rows = (
        (await db.execute(query.order_by(RemediationTask.id.desc()).limit(limit).offset(offset)))
        .scalars()
        .all()
    )
    return list(rows), total


def tasks_to_csv(tasks: list[dict[str, Any]]) -> str:
    """Render the export: one row per task with the decision evidence."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(CSV_COLUMNS)
    for row in tasks:
        for key in ("decided_at", "done_at", "detected_at", "opened_at"):
            value = row.get(key)
            if isinstance(value, datetime):
                row[key] = value.isoformat()
        accounts = row.get("accounts") or []
        row["accounts"] = "; ".join(str(account.get("native_id")) for account in accounts)
        writer.writerow([row.get(column, "") for column in CSV_COLUMNS])
    return buffer.getvalue()


async def my_tasks(db: AsyncSession, *, identity_id: int | None) -> dict[str, Any]:
    """The technician's page: tasks assigned to me + review items reassigned to me."""
    tasks = (
        (
            await db.execute(
                select(RemediationTask)
                .where(RemediationTask.assignee_identity_id == identity_id)
                .order_by(RemediationTask.id.desc())
            )
        )
        .scalars()
        .all()
    )
    items = (
        (
            await db.execute(
                select(CampaignItem)
                .join(Campaign, Campaign.id == CampaignItem.campaign_id)
                .where(
                    CampaignItem.assignee_identity_id == identity_id,
                    Campaign.status == "active",
                    CampaignItem.decision == "pending",
                )
                .order_by(CampaignItem.id.desc())
            )
        )
        .scalars()
        .all()
    )
    return {"tasks": list(tasks), "reviews": list(items)}


async def user_identity_label(db: AsyncSession, identity_id: int | None) -> str:
    if identity_id is None:
        return ""
    identity = await db.get(Identity, identity_id)
    return (identity.display_name or identity.username) if identity else ""


async def admin_task_recipients(db: AsyncSession) -> list[User]:
    return list(
        (await db.execute(select(User).where(User.role == "admin", User.is_active.is_(True))))
        .scalars()
        .all()
    )
