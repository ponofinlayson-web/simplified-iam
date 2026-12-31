"""Business-role membership: attribute-rule evaluation and member resolution."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.business_role import BusinessRole
from app.models.identity import Identity

# First-class identity columns an attribute rule may reference (after ``identity.attributes``).
_FIRST_CLASS_ATTRIBUTES = (
    "department",
    "title",
    "location",
    "lifecycle_state",
    "email",
    "username",
    "display_name",
    "first_name",
    "last_name",
)


def attribute_value(identity: Identity, key: str) -> Any:
    """Resolve an attribute from ``attributes`` first, then the first-class columns."""
    attributes = identity.attributes or {}
    if key in attributes:
        return attributes[key]
    return getattr(identity, key, None)


def _match_condition(identity: Identity, cond: dict[str, Any]) -> bool:
    op = cond.get("op", "eq")
    value = attribute_value(identity, cond.get("attribute", ""))
    if op == "exists":
        return value is not None and value != ""
    expected = cond.get("value")
    if op == "eq":
        return value == expected
    if op == "ne":
        return value != expected
    if op == "in":
        return value in (expected or [])
    if value is None or expected is None:
        return False
    if op == "contains":
        return str(expected) in str(value)
    if op == "starts_with":
        return str(value).startswith(str(expected))
    if op == "ends_with":
        return str(value).endswith(str(expected))
    return False


def matches_rule(identity: Identity, rule: dict[str, Any] | None) -> bool:
    """True when the identity satisfies ``{"all": [...], "any": [...]}``.

    ``all`` conditions must every one hold; ``any`` conditions require at least one match.
    An empty/absent rule matches nobody (a rule-only role has no rule-based members).
    """
    if not rule:
        return False
    all_conds = rule.get("all") or []
    any_conds = rule.get("any") or []
    if not all_conds and not any_conds:
        return False
    if any_conds and not any(_match_condition(identity, cond) for cond in any_conds):
        return False
    return all(_match_condition(identity, cond) for cond in all_conds)


async def rule_member_ids(db: AsyncSession, role: BusinessRole) -> set[int]:
    """Identities satisfying the role's membership rule.

    ``shortcut:`` evaluated in Python over the identity table (O(N)); a 100k-identity tenant
    will want an SQL filter for the common ``eq``/``contains`` cases — upgrade when M's roles
    get a scale pass.
    """
    if not role.membership_rule:
        return set()
    identities = (
        (await db.execute(select(Identity).where(Identity.is_active.is_(True)))).scalars().all()
    )
    return {identity.id for identity in identities if matches_rule(identity, role.membership_rule)}


async def resolve_members(db: AsyncSession, role: BusinessRole) -> list[tuple[Identity, str]]:
    """Return ``(identity, "rule"|"manual")`` for every member (rule ∪ manual, rule wins)."""
    manual = {identity.id: identity for identity in role.members}
    identities = (
        (await db.execute(select(Identity).where(Identity.is_active.is_(True)))).scalars().all()
    )
    rule_members = {
        identity.id: identity
        for identity in identities
        if matches_rule(identity, role.membership_rule)
    }
    resolved: dict[int, tuple[Identity, str]] = {}
    for identity_id, identity in manual.items():
        resolved[identity_id] = (identity, "manual")
    for identity_id, identity in rule_members.items():
        resolved[identity_id] = (identity, "rule")
    return list(resolved.values())
