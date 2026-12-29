"""Scoped notification rules (Phase K): most-specific-wins overrides.

A rule names an event and a scope (``all`` | ``source`` | ``access_profile`` |
``privileged_only``) plus extra recipients and an optional subject/intro override. When several
rules could match one reference, the most specific scope wins (``privileged_only`` >
``access_profile`` > ``source`` > ``all``); within equal specificity the lowest ``id`` wins.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.campaign import Campaign, CampaignItem
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.models.notifications import NotificationRule
from app.models.remediation import RemediationTask
from app.models.requests import AccessRequest
from app.models.routing import SelfApprovalOverride
from app.models.source import DataSource
from app.models.user import User

SCOPE_RANK = {"privileged_only": 3, "access_profile": 2, "source": 1, "all": 0}


async def rule_for(
    db: AsyncSession,
    event_key: str,
    *,
    source_id: int | None = None,
    access_profile_id: int | None = None,
    privileged: bool = False,
) -> NotificationRule | None:
    """Pick the enabled rule for ``event_key`` whose scope matches the reference.

    Most specific wins; equal specificity → lowest ``id``.
    """
    rules = (
        (
            await db.execute(
                select(NotificationRule).where(
                    NotificationRule.event_key == event_key,
                    NotificationRule.enabled.is_(True),
                )
            )
        )
        .scalars()
        .all()
    )
    best: NotificationRule | None = None
    for rule in rules:
        if rule.scope_kind == "source" and rule.source_id != source_id:
            continue
        if rule.scope_kind == "access_profile" and rule.access_profile_id != access_profile_id:
            continue
        if rule.scope_kind == "privileged_only" and not privileged:
            continue
        if best is None:
            best = rule
            continue
        rule_rank = SCOPE_RANK.get(rule.scope_kind, -1)
        best_rank = SCOPE_RANK.get(best.scope_kind, -1)
        if rule_rank > best_rank or (rule_rank == best_rank and rule.id < best.id):
            best = rule
    return best


async def _admins(db: AsyncSession) -> list[User]:
    return list(
        (await db.execute(select(User).where(User.role == "admin", User.is_active.is_(True))))
        .scalars()
        .all()
    )


async def _user_for_identity(db: AsyncSession, identity_id: int | None) -> User | None:
    if identity_id is None:
        return None
    return await db.scalar(
        select(User).where(User.identity_id == identity_id, User.is_active.is_(True))
    )


async def reference_scope(
    db: AsyncSession, *, reference_type: str, reference_id: int
) -> dict[str, Any]:
    """The matching inputs of a reference: source/access-profile id, identity, source, privileged.

    "source" / "access_profile" ids and the identity + source objects feed both the rule match
    and the extra-recipient role resolution.
    """
    source_id: int | None = None
    access_profile_id: int | None = None
    identity: Identity | None = None
    source: DataSource | None = None

    if reference_type == "campaign":
        campaign = await db.get(Campaign, reference_id)
        if campaign is not None:
            first_id = await db.scalar(
                select(CampaignItem.id)
                .where(CampaignItem.campaign_id == campaign.id, CampaignItem.decision == "pending")
                .order_by(CampaignItem.id)
                .limit(1)
            )
            if first_id is not None:
                item = await db.get(CampaignItem, first_id)
                identity = await db.get(Identity, item.identity_id)
                entitlement = await db.get(Entitlement, item.entitlement_id)
                source = await db.get(DataSource, entitlement.source_id) if entitlement else None
                source_id = source.id if source else None
    elif reference_type == "campaign_item":
        item = await db.get(CampaignItem, reference_id)
        if item is not None:
            identity = await db.get(Identity, item.identity_id)
            entitlement = await db.get(Entitlement, item.entitlement_id)
            source = await db.get(DataSource, entitlement.source_id) if entitlement else None
            source_id = source.id if source else None
    elif reference_type == "remediation_task":
        task = await db.get(RemediationTask, reference_id)
        if task is not None:
            identity = await db.get(Identity, task.identity_id)
            source = await db.get(DataSource, task.source_id)
            source_id = task.source_id
            if task.access_request_id is not None:
                request = await db.get(AccessRequest, task.access_request_id)
                access_profile_id = request.access_profile_id if request else None
    elif reference_type == "access_request":
        request = await db.get(AccessRequest, reference_id)
        if request is not None:
            identity = await db.get(Identity, request.identity_id)
            source = await db.get(DataSource, request.source_id)
            source_id = request.source_id
            access_profile_id = request.access_profile_id
    elif reference_type == "self_approval_override":
        override = await db.get(SelfApprovalOverride, reference_id)
        if override is not None:
            identity = await db.get(Identity, override.requested_for_identity_id)

    return {
        "source_id": source_id,
        "access_profile_id": access_profile_id,
        "identity": identity,
        "source": source,
        "privileged": await _reference_privileged(
            db, reference_type=reference_type, reference_id=reference_id
        ),
    }


async def _reference_privileged(
    db: AsyncSession, *, reference_type: str, reference_id: int
) -> bool:
    """True when the reference's in-scope entitlements include a privileged one."""
    if reference_type == "campaign":
        pending_entitlements = select(CampaignItem.entitlement_id).where(
            CampaignItem.campaign_id == reference_id, CampaignItem.decision == "pending"
        )
        return bool(
            await db.scalar(
                select(Entitlement.id)
                .where(
                    Entitlement.id.in_(pending_entitlements),
                    Entitlement.is_privileged.is_(True),
                )
                .limit(1)
            )
        )
    if reference_type == "campaign_item":
        item = await db.get(CampaignItem, reference_id)
        if item is None:
            return False
        entitlement = await db.get(Entitlement, item.entitlement_id)
        return bool(entitlement and entitlement.is_privileged)
    if reference_type == "remediation_task":
        task = await db.get(RemediationTask, reference_id)
        if task is None:
            return False
        if task.kind == "grant" and task.entitlements_json:
            return any(bool(entry.get("is_privileged")) for entry in task.entitlements_json)
        entitlement = await db.get(Entitlement, task.entitlement_id)
        return bool(entitlement and entitlement.is_privileged)
    if reference_type in ("access_request", "access_request_approval"):
        from app.models.access_profile import AccessProfile

        request = await db.get(AccessRequest, reference_id)
        if request is None:
            return False
        profile = await db.get(AccessProfile, request.access_profile_id)
        return bool(
            profile and any(entitlement.is_privileged for entitlement in profile.entitlements)
        )
    return False


async def resolve_extra_recipients(
    db: AsyncSession,
    rule: NotificationRule,
    *,
    reference_type: str,
    reference_id: int,
) -> list[tuple[Identity | None, User | None]]:
    """Resolve a rule's ``extra_recipients`` to (identity, user) pairs, admins as fallback."""
    from app.services.routing import resolve_route

    scope = await reference_scope(db, reference_type=reference_type, reference_id=reference_id)
    identity = scope["identity"]
    source = scope["source"]
    out: list[tuple[Identity | None, User | None]] = []
    for entry in rule.extra_recipients or []:
        if not isinstance(entry, dict):
            continue
        kind = entry.get("type")
        if kind == "identity":
            identity_id = entry.get("identity_id")
            ident = await db.get(Identity, identity_id) if identity_id else None
            out.append((ident, await _user_for_identity(db, identity_id)))
        elif kind == "role":
            role = entry.get("role")
            if role == "administrator":
                for admin in await _admins(db):
                    out.append((None, admin))
            elif role == "other":
                identity_id = entry.get("identity_id")
                ident = await db.get(Identity, identity_id) if identity_id else None
                out.append((ident, await _user_for_identity(db, identity_id)))
            else:
                resolution = await resolve_route(db, [role], identity=identity, source=source)
                if resolution.identity_id is not None:
                    out.append(
                        (
                            await db.get(Identity, resolution.identity_id),
                            await _user_for_identity(db, resolution.identity_id),
                        )
                    )
                elif resolution.role == "administrator" or resolution.is_admin_fallback:
                    for admin in await _admins(db):
                        out.append((None, admin))
    return out
