"""Routing: resolve "who" (manager / source owner / technician / administrator / other).

A route is an ordered list of roles. :func:`resolve_route` walks it and returns the first role
that resolves to somebody who is **not** the excluded person (the person under review, the
requester). Roles that cannot be resolved, or that resolve to the excluded person, are skipped
and the reason is recorded so the audit trail explains the choice. When nothing remains and
``fallback_to_admins`` is on, the admin row is returned (``assignee_identity_id = None`` means
"any administrator").
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.identity import Identity
from app.models.mixins import utcnow
from app.models.routing import ROUTE_ROLES, RoutingSettings
from app.models.source import DataSource

DEFAULT_REVOKE_ROUTE = ["technician", "source_owner", "administrator"]
DEFAULT_APPROVAL_ROUTE = ["manager", "source_owner"]
DEFAULT_FULFILMENT_ROUTE = ["technician", "administrator"]

ROLE_LABELS = {
    "manager": "Manager",
    "source_owner": "Source owner",
    "technician": "Technician",
    "administrator": "Administrators",
    "other": "Other",
}


@dataclass
class RouteResolution:
    """The outcome of walking a route."""

    role: str | None = None
    identity_id: int | None = None
    is_admin_fallback: bool = False
    skipped: list[dict[str, str]] = field(default_factory=list)
    roles_tried: list[str] = field(default_factory=list)

    @property
    def found(self) -> bool:
        return self.role is not None

    def as_dict(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "identity_id": self.identity_id,
            "is_admin_fallback": self.is_admin_fallback,
            "roles_tried": list(self.roles_tried),
            "skipped": list(self.skipped),
        }


def sanitize_route(value: Any, fallback: list[str]) -> list[str]:
    """Keep only known roles, de-duplicated, in order; empty or invalid → ``fallback``."""
    cleaned: list[str] = []
    for item in value or []:
        role = str(item).strip().lower()
        if role in ROUTE_ROLES and role not in cleaned:
            cleaned.append(role)
    return cleaned or list(fallback)


async def load_routing_settings(db: AsyncSession) -> RoutingSettings:
    """Load (or create with the seeded defaults) the routing settings singleton."""
    row = await db.get(RoutingSettings, 1)
    if row is None:
        row = RoutingSettings(
            id=1,
            default_revoke_route=list(DEFAULT_REVOKE_ROUTE),
            default_approval_route=list(DEFAULT_APPROVAL_ROUTE),
            default_fulfilment_route=list(DEFAULT_FULFILMENT_ROUTE),
            default_technician_identity_id=None,
            fallback_to_admins=True,
            allow_self_review=False,
            allow_on_behalf=True,
            require_justification=False,
            max_open_per_identity=5,
            updated_by="system",
        )
        db.add(row)
        await db.flush()
    return row


async def resolve_route(
    db: AsyncSession,
    roles: list[str],
    *,
    identity: Identity | None,
    source: DataSource | None = None,
    exclude_identity_id: int | None = None,
    other_identity_id: int | None = None,
    fallback_to_admins: bool = True,
    default_technician_identity_id: int | None = None,
    at_capacity: Callable[[int], Awaitable[bool]] | None = None,
) -> RouteResolution:
    """Return the first role in ``roles`` that resolves to someone other than the excluded person.

    ``administrator`` resolves to the admin row (``identity_id = None``); it is always
    "resolvable" because any administrator may act. ``other`` needs ``other_identity_id``.
    ``at_capacity`` (optional) lets a caller skip a resolved person who already has too many
    open tasks; the skip is recorded like any other.
    """
    resolution = RouteResolution()
    for role in sanitize_route(roles, ["administrator"]):
        resolution.roles_tried.append(role)
        candidate: int | None = None
        if role == "manager":
            candidate = identity.manager_identity_id if identity is not None else None
            if candidate is None:
                resolution.skipped.append({"role": role, "reason": "no manager"})
                continue
        elif role == "source_owner":
            candidate = source.owner_identity_id if source is not None else None
            if candidate is None:
                resolution.skipped.append({"role": role, "reason": "no source owner"})
                continue
        elif role == "technician":
            candidate = (
                source.technician_identity_id if source is not None else None
            ) or default_technician_identity_id
            if candidate is None:
                resolution.skipped.append({"role": role, "reason": "no technician"})
                continue
        elif role == "administrator":
            resolution.role = role
            resolution.identity_id = None
            return resolution
        elif role == "other":
            candidate = other_identity_id
            if candidate is None:
                resolution.skipped.append({"role": role, "reason": "no other identity configured"})
                continue
        else:  # pragma: no cover - sanitize_route drops unknown roles
            continue
        if exclude_identity_id is not None and candidate == exclude_identity_id:
            resolution.skipped.append({"role": role, "reason": "is the person under review"})
            continue
        if candidate is not None and at_capacity is not None and await at_capacity(candidate):
            resolution.skipped.append(
                {"role": role, "reason": "already has the maximum open tasks"}
            )
            continue
        resolution.role = role
        resolution.identity_id = candidate
        return resolution
    if fallback_to_admins:
        resolution.role = "administrator"
        resolution.identity_id = None
        resolution.is_admin_fallback = True
        return resolution
    return resolution


async def resolve_for_item(
    db: AsyncSession,
    roles: list[str],
    *,
    identity: Identity,
    source: DataSource | None,
    exclude_identity_id: int | None,
    other_identity_id: int | None = None,
    at_capacity: Callable[[int], Awaitable[bool]] | None = None,
) -> RouteResolution:
    """Resolve a route with the instance's routing settings (fallback + default technician)."""
    settings = await load_routing_settings(db)
    return await resolve_route(
        db,
        roles,
        identity=identity,
        source=source,
        exclude_identity_id=exclude_identity_id,
        other_identity_id=other_identity_id,
        fallback_to_admins=settings.fallback_to_admins,
        default_technician_identity_id=settings.default_technician_identity_id,
        at_capacity=at_capacity,
    )


async def admin_ids(db: AsyncSession) -> list[int]:
    """Application administrators (user ids), used for notifications to "administrators"."""
    from app.models.user import User

    return [
        int(row)
        for row in (
            await db.execute(select(User.id).where(User.role == "admin", User.is_active.is_(True)))
        ).scalars()
    ]


async def identity_label(db: AsyncSession, identity_id: int | None) -> str | None:
    if identity_id is None:
        return None
    identity = await db.get(Identity, identity_id)
    if identity is None:
        return None
    return identity.display_name or identity.username


def routing_out(row: RoutingSettings) -> dict[str, Any]:
    """Serialise the singleton for the API."""
    return {
        "default_revoke_route": sanitize_route(row.default_revoke_route, DEFAULT_REVOKE_ROUTE),
        "default_approval_route": sanitize_route(
            row.default_approval_route, DEFAULT_APPROVAL_ROUTE
        ),
        "default_fulfilment_route": sanitize_route(
            row.default_fulfilment_route, DEFAULT_FULFILMENT_ROUTE
        ),
        "default_technician_identity_id": row.default_technician_identity_id,
        "fallback_to_admins": bool(row.fallback_to_admins),
        "allow_self_review": bool(row.allow_self_review),
        "allow_on_behalf": bool(row.allow_on_behalf),
        "require_justification": bool(row.require_justification),
        "max_open_per_identity": int(row.max_open_per_identity or 5),
        "updated_by": row.updated_by,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


async def apply_routing_settings(db: AsyncSession, payload: Any, *, actor: str) -> RoutingSettings:
    """Validate and persist the singleton; returns the row and the before/after diff."""
    row = await load_routing_settings(db)
    row.default_revoke_route = sanitize_route(payload.default_revoke_route, DEFAULT_REVOKE_ROUTE)
    row.default_approval_route = sanitize_route(
        payload.default_approval_route, DEFAULT_APPROVAL_ROUTE
    )
    row.default_fulfilment_route = sanitize_route(
        payload.default_fulfilment_route, DEFAULT_FULFILMENT_ROUTE
    )
    row.default_technician_identity_id = payload.default_technician_identity_id
    row.fallback_to_admins = bool(payload.fallback_to_admins)
    row.allow_self_review = bool(payload.allow_self_review)
    row.allow_on_behalf = bool(payload.allow_on_behalf)
    row.require_justification = bool(payload.require_justification)
    row.max_open_per_identity = int(payload.max_open_per_identity)
    row.updated_by = actor
    row.updated_at = utcnow()
    await db.flush()
    return row
