"""Birthright: a business role's bundled access profiles become access for its members.

Non-privileged profiles are auto-approved (a request created directly as ``approved`` with an
open grant task); privileged profiles route through the normal approval flow. Every path reuses
the existing request machinery — no source write-back.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.models.access_profile import AccessProfile
from app.models.business_role import BusinessRole
from app.models.identity import Identity
from app.models.mixins import utcnow
from app.models.requests import OPEN_REQUEST_STATUSES, AccessRequest
from app.models.user import User
from app.services.requests.common import identity_holds_all, profile_privileged
from app.services.requests.fulfilment import open_grant_task
from app.services.requests.notifications import notify_approvers
from app.services.requests.routing import dedupe_assignees
from app.services.requests.submit import _create_approval_rows, preview_route
from app.services.sod.preventive import check_additions


async def _open_request_exists(db: AsyncSession, identity_id: int, access_profile_id: int) -> bool:
    return (
        await db.scalar(
            select(AccessRequest.id)
            .where(
                AccessRequest.identity_id == identity_id,
                AccessRequest.access_profile_id == access_profile_id,
                AccessRequest.status.in_(OPEN_REQUEST_STATUSES),
            )
            .limit(1)
        )
        is not None
    )


async def _create_routed_request(
    db: AsyncSession,
    profile: AccessProfile,
    identity: Identity,
    actor_user: User,
    justification: str,
) -> None:
    """Create a normal (routed) birthright request for a privileged profile.

    Birthright is a system action, so the request is built directly from the resolved route
    rather than through :func:`create_request` (which enforces the on-behalf requester rules for
    a person requesting for somebody else).
    """
    route = await preview_route(db, profile=profile, recipient=identity, requester_identity_id=None)
    request = AccessRequest(
        identity_id=identity.id,
        requested_by_user_id=actor_user.id,
        on_behalf=True,
        access_profile_id=profile.id,
        source_id=profile.source_id,
        status="pending_override" if route.needs_override else "pending",
        justification=justification,
    )
    db.add(request)
    await db.flush()
    await _create_approval_rows(
        db,
        request,
        steps=dedupe_assignees(route.steps),
        actor=actor_user.username,
        justification=justification,
    )
    await append_audit(
        db,
        actor=actor_user.username,
        action="request.birthright_routed",
        entity_type="access_request",
        entity_id=request.id,
        details={
            "identity_id": identity.id,
            "access_profile_id": profile.id,
            "route": route.as_dict(),
        },
        ip_address=None,
    )
    await notify_approvers(db, request, steps=route.steps)
    await db.flush()


async def generate_birthright(
    db: AsyncSession,
    role: BusinessRole,
    identity_ids: list[int],
    actor_user: User,
    ip_address: str | None = None,
) -> dict[str, int]:
    """Create birthright requests for the given members; auto-approve non-privileged profiles.

    Each member gets one request per active, requestable bundled profile they do not already
    hold (by entitlement or by profile assignment) and have no open request for. A separation-
    of-duties ``block`` policy skips the grant (never silently violates a policy).
    """
    results: dict[str, int] = {"auto_approved": 0, "routed": 0, "skipped": 0}
    if not identity_ids:
        return results
    identities = (
        (await db.execute(select(Identity).where(Identity.id.in_(identity_ids)))).scalars().all()
    )
    for identity in identities:
        for profile in role.access_profiles:
            if not profile.is_active or not profile.requestable:
                results["skipped"] += 1
                continue
            if identity in profile.identities:
                results["skipped"] += 1
                continue
            entitlement_ids = {item.id for item in profile.entitlements}
            if await identity_holds_all(
                db, identity.id, list(entitlement_ids), source_id=profile.source_id
            ):
                results["skipped"] += 1
                continue
            if await _open_request_exists(db, identity.id, profile.id):
                results["skipped"] += 1
                continue
            sod = await check_additions(
                db, identity_id=identity.id, added_entitlement_ids=entitlement_ids
            )
            if sod.blocked:
                results["skipped"] += 1
                continue
            justification = f"Birthright access from business role {role.name}"
            if await profile_privileged(db, profile):
                await _create_routed_request(db, profile, identity, actor_user, justification)
                results["routed"] += 1
                continue
            request = AccessRequest(
                identity_id=identity.id,
                requested_by_user_id=actor_user.id,
                on_behalf=True,
                access_profile_id=profile.id,
                source_id=profile.source_id,
                status="approved",
                justification=justification,
                approved_at=utcnow(),
                decided_at=utcnow(),
            )
            db.add(request)
            await db.flush()
            task = await open_grant_task(
                db, request, actor=actor_user.username, ip_address=ip_address
            )
            request.fulfilment_task_id = task.id
            await append_audit(
                db,
                actor=actor_user.username,
                action="request.birthright_auto_approved",
                entity_type="access_request",
                entity_id=request.id,
                details={
                    "identity_id": identity.id,
                    "access_profile_id": profile.id,
                    "business_role_id": role.id,
                    "business_role_name": role.name,
                },
                ip_address=ip_address,
            )
            results["auto_approved"] += 1
    await db.flush()
    return results
