"""Submit an access request: validations, the route, one approval row per role.

The validations run in this order and each is a sentence the UI can show as it is: profile
exists → active → requestable → recipient allowed (self, or a report when on-behalf is enabled)
→ does not already hold everything → no open duplicate → under ``max_open_per_identity`` →
justification (required, or for a privileged profile) → the route. Phase I inserts its
separation-of-duties check before the insert.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.models.access_profile import AccessProfile
from app.models.identity import Identity
from app.models.mixins import utcnow
from app.models.requests import (
    OPEN_REQUEST_STATUSES,
    AccessRequest,
    AccessRequestApproval,
    AccessRequestComment,
)
from app.models.user import User
from app.services.requests.common import (
    RequestError,
    actor_identity,
    identity_holds_all,
    name_of,
    open_request_count,
    profile_privileged,
)
from app.services.requests.notifications import notify_approvers
from app.services.requests.routing import (
    RequestRoute,
    RouteStep,
    dedupe_assignees,
    resolve_request_route,
)
from app.services.routing import load_routing_settings
from app.services.sod.preventive import check_additions

OPEN_STATUSES = OPEN_REQUEST_STATUSES

# ------------------------------------------------------------------------------------------
# Routing preview (modal, submit, reassign)
# -----------------------------------------------------------------------------------------


async def preview_route(
    db: AsyncSession,
    *,
    profile: Any,
    recipient: Identity,
    requester_identity_id: int | None,
) -> RequestRoute:
    """Resolve the profile's route for a recipient, excluding the recipient and the requester."""
    from app.models.source import DataSource

    settings = await load_routing_settings(db)
    source = await db.get(DataSource, profile.source_id)
    roles = profile.approval_route
    if roles is None:
        roles = settings.default_approval_route
    return await resolve_request_route(
        db,
        list(roles or []),
        identity=recipient,
        source=source,
        settings=settings,
        exclude_identity_ids={recipient.id, requester_identity_id},
        other_identity_id=profile.route_other_identity_id,
        honor_delegation=True,
    )


def effective_route(profile: Any, settings: Any) -> list[str]:
    """The profile's own route, else the default approval route."""
    if profile.approval_route is not None:
        return list(profile.approval_route)
    return list(settings.default_approval_route or [])


def _naive_utc(value: datetime | None) -> datetime | None:
    """Normalise a client datetime to naive UTC (the storage convention)."""
    if value is None:
        return None
    if value.tzinfo is not None:
        from datetime import UTC

        value = value.astimezone(UTC).replace(tzinfo=None)
    return value


def _validate_window(starts_at: datetime | None, expires_at: datetime | None) -> None:
    """The window rules: ``expires_at`` after ``starts_at`` and in the future."""
    if starts_at is not None and expires_at is not None and expires_at <= starts_at:
        raise RequestError(422, "Expiry must be after the start time")
    if expires_at is not None and expires_at <= utcnow():
        raise RequestError(422, "Expiry must be in the future")


# ------------------------------------------------------------------------------------------
# Submit
# -----------------------------------------------------------------------------------------


async def create_request(
    db: AsyncSession,
    user: User,
    *,
    access_profile_id: int,
    identity_id: int | None = None,
    justification: str | None = None,
    comment: str | None = None,
    starts_at: datetime | None = None,
    expires_at: datetime | None = None,
    ip_address: str | None = None,
) -> AccessRequest:
    """Submit a request for a profile; every validation failure is a 4xx with a sentence."""

    starts_at = _naive_utc(starts_at)
    expires_at = _naive_utc(expires_at)
    _validate_window(starts_at, expires_at)

    settings = await load_routing_settings(db)
    profile = await db.get(AccessProfile, access_profile_id)
    if profile is None:
        raise RequestError(404, "Access profile not found")
    if not profile.is_active:
        raise RequestError(400, "Inactive access profiles cannot be requested")
    if not profile.requestable:
        raise RequestError(400, "This access profile is not requestable")

    requester = await actor_identity(db, user)
    recipient = await _recipient(
        db,
        user=user,
        identity_id=identity_id,
        requester_identity=requester,
        allow_on_behalf=settings.allow_on_behalf,
    )
    if not recipient.is_active or recipient.lifecycle_state not in ("active", "leave", "prehire"):
        raise RequestError(400, f"{name_of(recipient)} is not an active identity")

    entitlement_ids = [item.id for item in profile.entitlements]
    if await identity_holds_all(db, recipient.id, entitlement_ids, source_id=profile.source_id):
        raise RequestError(
            409,
            f"{name_of(recipient)} already holds every entitlement in {profile.name}",
            code="already_has_access",
        )
    duplicate = await db.scalar(
        select(AccessRequest).where(
            AccessRequest.identity_id == recipient.id,
            AccessRequest.access_profile_id == profile.id,
            AccessRequest.status.in_(OPEN_STATUSES),
        )
    )
    if duplicate is not None:
        raise RequestError(
            409,
            f"An open request for {profile.name} already exists for {name_of(recipient)}",
            code="duplicate_open_request",
        )
    open_count = await open_request_count(db, recipient.id)
    if open_count >= int(settings.max_open_per_identity):
        raise RequestError(
            400,
            f"{name_of(recipient)} already has {open_count} open request(s); the limit is "
            f"{settings.max_open_per_identity}",
            code="too_many_open_requests",
        )
    privileged = await profile_privileged(db, profile)
    if (settings.require_justification or privileged) and not (justification or "").strip():
        raise RequestError(
            400,
            "A justification is required"
            + (" for a privileged access profile" if privileged else ""),
            code="justification_required",
        )
    # Phase I: separation-of-duties — a ``block`` policy refuses the request, a ``warn``
    # policy lets it through with its conflicts recorded on the request (``policy_flags``).
    sod = await check_additions(
        db,
        identity_id=recipient.id,
        added_entitlement_ids={item.id for item in profile.entitlements},
    )
    if sod.blocked:
        names = ", ".join(sorted({item["policy_name"] for item in sod.blocking}))
        raise RequestError(
            409,
            f"{name_of(recipient)} cannot be granted {profile.name}: it conflicts with {names}",
            code="policy_violation",
            violations=sod.blocking,
        )
    route = await preview_route(
        db,
        profile=profile,
        recipient=recipient,
        requester_identity_id=requester.id if requester else None,
    )
    request = AccessRequest(
        identity_id=recipient.id,
        requested_by_user_id=user.id,
        on_behalf=requester is None or recipient.id != requester.id,
        access_profile_id=profile.id,
        source_id=profile.source_id,
        status="pending_override" if route.needs_override else "pending",
        justification=(justification or "").strip() or None,
        starts_at=starts_at,
        expires_at=expires_at,
        policy_flags=sod.warning or None,
    )
    db.add(request)
    await db.flush()
    await _create_approval_rows(
        db,
        request,
        steps=dedupe_assignees(route.steps),
        actor=user.username,
        justification=request.justification,
    )
    if (comment or "").strip():
        db.add(
            AccessRequestComment(
                request_id=request.id,
                author_user_id=user.id,
                author=user.username,
                body=comment.strip(),
            )
        )
    await append_audit(
        db,
        actor=user.username,
        action="request.create",
        entity_type="access_request",
        entity_id=request.id,
        details={
            "identity_id": recipient.id,
            "access_profile_id": profile.id,
            "source_id": profile.source_id,
            "on_behalf": request.on_behalf,
            "status": request.status,
            "route": route.as_dict(),
        },
        ip_address=ip_address,
    )
    await notify_approvers(db, request, steps=route.steps)
    await db.flush()
    return request


async def _recipient(
    db: AsyncSession,
    *,
    user: User,
    identity_id: int | None,
    requester_identity: Identity | None,
    allow_on_behalf: bool,
) -> Identity:
    """Who the request is for: an admin picks anybody, a manager picks their reports."""
    if identity_id is None or (requester_identity and identity_id == requester_identity.id):
        if requester_identity is None:
            raise RequestError(
                400,
                "Your login is not linked to an identity, so you cannot request access for "
                "yourself. Ask an administrator to link it, or request on somebody's behalf.",
                code="no_linked_identity",
            )
        return requester_identity
    if requester_identity is None:
        raise RequestError(
            400,
            "Your login is not linked to an identity, so you cannot request access for "
            "somebody else. Ask an administrator to link it.",
            code="no_linked_identity",
        )
    target = await db.get(Identity, identity_id)
    if target is None:
        raise RequestError(404, "That identity does not exist")
    if user.role == "admin":
        return target
    if not allow_on_behalf:
        raise RequestError(403, "Requesting access on behalf of somebody else is disabled")
    if target.manager_identity_id != requester_identity.id:
        raise RequestError(
            403,
            f"You can only request access for your own reports; {name_of(target)} does not "
            "report to you",
        )
    return target


async def _create_approval_rows(
    db: AsyncSession,
    request: AccessRequest,
    *,
    steps: list[RouteStep],
    actor: str,
    justification: str | None,
) -> None:
    """Insert one approval row per step; a locked row opens a self-approval override."""
    from app.services.independence import request_override

    for step in steps:
        row = AccessRequestApproval(
            request_id=request.id,
            role=step.role,
            assignee_identity_id=step.assignee_identity_id,
            delegated_from_identity_id=step.delegated_from_identity_id,
            status="locked" if step.locked else "pending",
            skip_reason=step.lock_reason if step.locked else None,
        )
        db.add(row)
        await db.flush()
        if not step.locked:
            continue
        await request_override(
            db,
            reference_type="access_request_approval",
            reference_id=row.id,
            requested_for_identity_id=step.assignee_identity_id,
            reason=(justification or "").strip() or "Self-approval requested at submit time",
            actor=actor,
            actor_identity_id=step.assignee_identity_id,
            is_admin=True,
        )


__all__ = ["OPEN_STATUSES", "create_request", "effective_route", "preview_route"]
