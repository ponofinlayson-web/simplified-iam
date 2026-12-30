"""Time-bound access (Phase N): auto-grant at ``starts_at``, auto-revoke at ``expires_at``.

The sweep runs on the leased, single-owner ``time_bound_access`` scheduler job (or the on-demand
``POST /api/time-bound/run``). It is two steps in one pass:

- **auto-grant** — a ``scheduled`` request whose ``starts_at`` is due gets its grant task
  opened (``open_grant_task`` is idempotent), its status moved to ``approved`` and the
  ``request_activated`` outcome sent.
- **auto-revoke** — a ``fulfilled`` request whose ``expires_at`` is due gets one ``remove``
  remediation task per profile entitlement the recipient still holds, its status moved to the
  terminal ``expired`` and the ``request_expired`` outcome sent.

Each request is processed at most once: the status transition (``scheduled`` → ``approved``,
``fulfilled`` → ``expired``) is the idempotency guard, and a failing request is caught and
audited without blocking the rest of the sweep. Auto-grant/auto-revoke open tasks — they never
write to a source.
"""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.models.access_profile import AccessProfile
from app.models.identity import Identity
from app.models.mixins import utcnow
from app.models.remediation import RemediationTask
from app.models.requests import AccessRequest
from app.models.source import DataSource
from app.services.requests.common import identity_holds_all
from app.services.requests.fulfilment import open_grant_task
from app.services.requests.notifications import notify_outcome
from app.services.routing import DEFAULT_REVOKE_ROUTE, load_routing_settings, resolve_for_item

logger = logging.getLogger("simplified-iam.time_bound")

ACTOR = "system:time_bound"


async def sweep_time_bound(db: AsyncSession) -> dict[str, int]:
    """Run both steps once; returns ``{granted, revoked, errors}``."""
    now = utcnow()
    counts = {"granted": 0, "revoked": 0, "errors": 0}

    scheduled = (
        (
            await db.execute(
                select(AccessRequest).where(
                    AccessRequest.status == "scheduled",
                    AccessRequest.starts_at.is_not(None),
                    AccessRequest.starts_at <= now,
                )
            )
        )
        .scalars()
        .all()
    )
    for request in scheduled:
        try:
            task = await open_grant_task(db, request, actor=ACTOR)
            request.status = "approved"
            request.fulfilment_task_id = task.id
            await notify_outcome(db, request, event_key="request_activated")
            await append_audit(
                db,
                actor=ACTOR,
                action="request.auto_grant",
                entity_type="access_request",
                entity_id=request.id,
                details={
                    "request_id": request.id,
                    "identity_id": request.identity_id,
                    "access_profile_id": request.access_profile_id,
                    "starts_at": request.starts_at.isoformat() if request.starts_at else None,
                    "task_id": task.id,
                },
            )
            counts["granted"] += 1
        except Exception as exc:  # noqa: BLE001 - one failing request never blocks the sweep
            counts["errors"] += 1
            await _audit_failure(db, request, "request.auto_grant", exc)

    fulfilled = (
        (
            await db.execute(
                select(AccessRequest).where(
                    AccessRequest.status == "fulfilled",
                    AccessRequest.expires_at.is_not(None),
                    AccessRequest.expires_at <= now,
                )
            )
        )
        .scalars()
        .all()
    )
    for request in fulfilled:
        try:
            task_ids = await _open_remove_tasks(db, request)
            request.status = "expired"
            await notify_outcome(db, request, event_key="request_expired")
            await append_audit(
                db,
                actor=ACTOR,
                action="request.auto_revoke",
                entity_type="access_request",
                entity_id=request.id,
                details={
                    "request_id": request.id,
                    "identity_id": request.identity_id,
                    "access_profile_id": request.access_profile_id,
                    "expires_at": request.expires_at.isoformat() if request.expires_at else None,
                    "task_ids": task_ids,
                },
            )
            counts["revoked"] += 1
        except Exception as exc:  # noqa: BLE001 - one failing request never blocks the sweep
            counts["errors"] += 1
            await _audit_failure(db, request, "request.auto_revoke", exc)

    await db.flush()
    return counts


async def _held_entitlement_ids(db: AsyncSession, request: AccessRequest) -> list[int]:
    """The profile entitlements the recipient still holds (each becomes a remove task)."""
    profile = await db.get(AccessProfile, request.access_profile_id)
    if profile is None:
        return []
    held: list[int] = []
    for item in profile.entitlements:
        if await identity_holds_all(
            db, request.identity_id, [item.id], source_id=request.source_id
        ):
            held.append(item.id)
    return held


async def _open_remove_task(
    db: AsyncSession, request: AccessRequest, entitlement_id: int
) -> RemediationTask:
    """One ``remove`` task for one held entitlement, routed like a Phase L ``task(remove)``."""
    from app.services.remediation import _notify_task

    settings = await load_routing_settings(db)
    identity = await db.get(Identity, request.identity_id)
    source = await db.get(DataSource, request.source_id)
    resolution = await resolve_for_item(
        db,
        settings.default_revoke_route or DEFAULT_REVOKE_ROUTE,
        identity=identity,
        source=source,
        exclude_identity_id=request.identity_id,
    )
    task = RemediationTask(
        kind="remove",
        identity_id=request.identity_id,
        entitlement_id=entitlement_id,
        source_id=request.source_id,
        assignee_identity_id=resolution.identity_id,
        route_used=resolution.as_dict(),
        status="open",
        decided_by=ACTOR,
        decided_at=utcnow(),
        decided_comment="Access window ended (time-bound revocation)",
        verification="pending",
    )
    db.add(task)
    await db.flush()
    await append_audit(
        db,
        actor=ACTOR,
        action="remediation.open",
        entity_type="remediation_task",
        entity_id=task.id,
        details={
            "kind": "remove",
            "access_request_id": request.id,
            "identity_id": request.identity_id,
            "entitlement_id": entitlement_id,
            "source_id": request.source_id,
            "route_used": resolution.as_dict(),
            "assignee_identity_id": resolution.identity_id,
        },
    )
    await _notify_task(db, task, campaign=None, actor=ACTOR)
    return task


async def _open_remove_tasks(db: AsyncSession, request: AccessRequest) -> list[int]:
    """Open a remove task per held profile entitlement; returns the task ids."""
    ids = await _held_entitlement_ids(db, request)
    return [(await _open_remove_task(db, request, entitlement_id)).id for entitlement_id in ids]


async def _audit_failure(
    db: AsyncSession, request: AccessRequest, action: str, exc: Exception
) -> None:
    """Record a failed auto-grant/auto-revoke so the sweep's skip is auditable."""
    error = str(exc) or exc.__class__.__name__
    logger.warning("%s failed for request %s: %s", action, request.id, error)
    try:
        await append_audit(
            db,
            actor=ACTOR,
            action=f"{action}_failed",
            entity_type="access_request",
            entity_id=request.id,
            details={"request_id": request.id, "error": error},
        )
    except Exception:  # noqa: BLE001 - auditing must never block the sweep
        logger.warning("could not audit %s failure for request %s", action, request.id)
