"""Route resolution for access requests: every role resolves, nobody is skipped silently.

Run 1's :func:`resolve_route` walks a route and returns the **first** role that resolves to
somebody other than the excluded person. An access request needs something different: every
role of the route becomes an approval row (parallel approvals), and a role that resolves to the
**recipient** or the **requester** is kept as a ``locked`` row so an administrator has to
approve a self-approval override before that person may decide. :func:`resolve_request_route`
returns one :class:`RouteStep` per role in order; the caller turns the steps into rows.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.identity import Identity
from app.models.routing import RoutingSettings
from app.models.source import DataSource
from app.services.routing import sanitize_route

LOCK_REASON = "self-approval: needs an override"
ADMIN_LABEL = "Administrators"


@dataclass
class RouteStep:
    """One role of the route, resolved to a person (or the administrator row)."""

    role: str
    assignee_identity_id: int | None
    locked: bool = False
    lock_reason: str | None = None
    # Phase N: the person whose authority the assignee is exercising (null when not delegated).
    delegated_from_identity_id: int | None = None

    @property
    def admin(self) -> bool:
        return self.assignee_identity_id is None

    def as_dict(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "assignee_identity_id": self.assignee_identity_id,
            "locked": self.locked,
            "lock_reason": self.lock_reason,
            "delegated_from_identity_id": self.delegated_from_identity_id,
        }


@dataclass
class RequestRoute:
    """The resolved route plus the context the audit trail needs."""

    roles: list[str] = field(default_factory=list)
    steps: list[RouteStep] = field(default_factory=list)
    skipped: list[dict[str, str]] = field(default_factory=list)
    admin_fallback: bool = False

    @property
    def needs_override(self) -> bool:
        return any(step.locked for step in self.steps)

    def as_dict(self) -> dict[str, Any]:
        return {
            "roles": list(self.roles),
            "steps": [step.as_dict() for step in self.steps],
            "skipped": list(self.skipped),
            "admin_fallback": self.admin_fallback,
        }


def _candidate(
    role: str,
    *,
    identity: Identity | None,
    source: DataSource | None,
    other_identity_id: int | None,
    default_technician_identity_id: int | None,
) -> int | None:
    """Who the role points at before the exclusion rules (``None`` = unresolved or admins)."""
    if role == "manager":
        return identity.manager_identity_id if identity is not None else None
    if role == "source_owner":
        return source.owner_identity_id if source is not None else None
    if role == "technician":
        return (
            source.technician_identity_id if source is not None else None
        ) or default_technician_identity_id
    if role == "other":
        return other_identity_id
    return None


async def resolve_request_route(
    db: AsyncSession,
    roles: list[str],
    *,
    identity: Identity | None,
    source: DataSource | None,
    settings: RoutingSettings,
    exclude_identity_ids: set[int | None],
    other_identity_id: int | None = None,
    honor_delegation: bool = False,
) -> RequestRoute:
    """Resolve **every** role of ``roles``; a role naming an excluded person is locked.

    ``exclude_identity_ids`` carries the recipient and the requester. A role that resolves to
    one of them is returned as a ``locked`` step (the caller opens the override); a role that
    resolves to nobody is recorded in ``skipped``. When no role resolved at all and the settings
    allow it, one administrator step is appended as a fallback.

    ``honor_delegation`` substitutes the role's candidate with their active delegate (Phase N):
    the delegate becomes the assignee and ``delegated_from_identity_id`` records the candidate.
    The self-approval exclusion applies to the *delegate* — a delegate never approves their own
    access.
    """
    route = RequestRoute(roles=sanitize_route(roles, ["administrator"]))
    seen: set[tuple[str, int | None]] = set()
    for role in route.roles:
        if role == "administrator":
            candidate = None
        else:
            candidate = _candidate(
                role,
                identity=identity,
                source=source,
                other_identity_id=other_identity_id,
                default_technician_identity_id=settings.default_technician_identity_id,
            )
            if candidate is None:
                route.skipped.append({"role": role, "reason": f"no {role.replace('_', ' ')}"})
                continue
        delegated_from: int | None = None
        if candidate is not None and honor_delegation:
            from app.services.delegation import active_delegate

            resolved = await active_delegate(db, candidate)
            if resolved is not None:
                delegated_from = candidate
                candidate = resolved[1].id
        if (role, candidate) in seen:
            continue
        seen.add((role, candidate))
        if candidate is not None and candidate in exclude_identity_ids:
            route.steps.append(
                RouteStep(
                    role=role,
                    assignee_identity_id=candidate,
                    locked=True,
                    lock_reason=LOCK_REASON,
                    delegated_from_identity_id=delegated_from,
                )
            )
            continue
        route.steps.append(
            RouteStep(
                role=role,
                assignee_identity_id=candidate,
                delegated_from_identity_id=delegated_from,
            )
        )
    if not route.steps and settings.fallback_to_admins:
        route.steps.append(RouteStep(role="administrator", assignee_identity_id=None))
        route.admin_fallback = True
    return route


def dedupe_assignees(steps: list[RouteStep]) -> list[RouteStep]:
    """One row per person: when the manager is also the source owner, the first role wins.

    A locked row and an unlocked row never collapse into one another — a locked person must
    stay visible as locked.
    """
    result: list[RouteStep] = []
    seen: set[tuple[int | None, bool]] = set()
    for step in steps:
        key = (step.assignee_identity_id, step.locked)
        if key in seen:
            continue
        seen.add(key)
        result.append(step)
    return result


def route_sentence(names: list[str], *, locked: bool) -> str:
    """``Alice (manager) and Frank (source owner) will approve by email.``"""
    if not names:
        return "Nobody is configured to approve this request."
    joined = names[0] if len(names) == 1 else ", ".join(names[:-1]) + f" and {names[-1]}"
    suffix = " — an administrator must approve a self-approval override first" if locked else ""
    return f"{joined} will approve by email.{suffix}"
