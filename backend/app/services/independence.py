"""Reviewer independence: self-review is impossible unless an administrator approves an override.

Three layers, all enforced server-side:

1. **Generation** — an item whose identity is the campaign reviewer is auto-reassigned to
   the manager (reason recorded) or left ``self_review_locked`` when there is no manager.
2. **Decision time** — ``ensure_item_independence`` refuses any actor who *is* the item's
   identity, administrators included (403 ``self_review_requires_override``) unless the
   campaign allows self-review or an approved override exists for the item.
3. **Override** — the locked person (or an admin) requests one with a reason; an admin
   **other than that person** decides. An admin can never approve their own override.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.models.campaign import Campaign, CampaignItem
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.models.mixins import utcnow
from app.models.notifications import Notification
from app.models.requests import AccessRequestApproval
from app.models.routing import SelfApprovalOverride
from app.models.source import DataSource
from app.models.user import User
from app.services.campaign_errors import CampaignError
from app.services.policies import action_link, close_all_for_reference, notify_event
from app.services.routing import resolve_for_item

logger = logging.getLogger("simplified-iam.independence")

SELF_REVIEW_CODE = "self_review_requires_override"
AUTO_REASSIGN_REASON = "self-review: assigned to the manager"


class IndependenceError(CampaignError):
    """An independence rule violation (mapped to {detail} like campaign errors)."""

    def __init__(self, status_code: int, detail: str, *, code: str | None = None) -> None:
        super().__init__(status_code, detail, code=code)


def _audit_ip(request: Any) -> str | None:
    forwarded = getattr(request, "headers", {}).get("x-forwarded-for") if request else None
    if forwarded:
        return forwarded.split(",")[0].strip()
    client = getattr(request, "client", None) if request else None
    return client.host if client else None


async def approved_override_for(
    db: AsyncSession, item: CampaignItem
) -> SelfApprovalOverride | None:
    """The approved override that unlocks this item, when there is one."""
    if item.override_id is not None:
        row = await db.get(SelfApprovalOverride, item.override_id)
        if row is not None and row.status == "approved":
            return row
    row = await db.scalar(
        select(SelfApprovalOverride)
        .where(
            SelfApprovalOverride.reference_type == "campaign_item",
            SelfApprovalOverride.reference_id == item.id,
            SelfApprovalOverride.status == "approved",
        )
        .limit(1)
    )
    return row


async def is_self_review(item: CampaignItem, *, actor_identity_id: int | None) -> bool:
    return actor_identity_id is not None and item.identity_id == actor_identity_id


async def ensure_item_independence(
    db: AsyncSession,
    campaign: Campaign,
    item: CampaignItem,
    *,
    actor_identity_id: int | None,
    is_admin: bool,
) -> SelfApprovalOverride | None:
    """Raise when the actor is the person under review without an approved override."""
    if not await is_self_review(item, actor_identity_id=actor_identity_id):
        return None
    if campaign.allow_self_review:
        return None
    override = await approved_override_for(db, item)
    if override is not None:
        return override
    raise IndependenceError(
        403,
        "You cannot certify your own access. Request an override (an administrator other than "
        "you must approve it) or reassign the item.",
        code=SELF_REVIEW_CODE,
    )


async def ensure_can_decide_item(
    db: AsyncSession,
    campaign: Campaign,
    item: CampaignItem,
    *,
    actor_identity_id: int | None,
    is_admin: bool,
) -> SelfApprovalOverride | None:
    """The actor must be the item's effective assignee (or an admin) and never the reviewee."""
    if not is_admin:
        assignee = item.assignee_identity_id or campaign.reviewer_identity_id
        if assignee is None or assignee != actor_identity_id:
            raise IndependenceError(403, "You are not the assignee for this item")
    return await ensure_item_independence(
        db, campaign, item, actor_identity_id=actor_identity_id, is_admin=is_admin
    )


async def apply_generation_rules(db: AsyncSession, item: CampaignItem, campaign: Campaign) -> None:
    """Auto-reassign a reviewer's own item to the manager, or lock it when there is none."""
    if campaign.allow_self_review:
        return
    if campaign.reviewer_identity_id is None or item.identity_id != campaign.reviewer_identity_id:
        return
    identity = await db.get(Identity, item.identity_id)
    manager_id = identity.manager_identity_id if identity is not None else None
    if manager_id is not None and manager_id != item.identity_id:
        item.assignee_identity_id = manager_id
        item.reassigned_from_identity_id = campaign.reviewer_identity_id
        item.reassignment_reason = AUTO_REASSIGN_REASON
        item.self_review_locked = False
        return
    item.assignee_identity_id = campaign.reviewer_identity_id
    item.self_review_locked = True
    item.reassignment_reason = "self-review: locked (no manager)"
    item.reassigned_from_identity_id = None


async def locked_count(db: AsyncSession, identity_id: int | None) -> int:
    """How many of the actor's own items are locked (badge on My reviews)."""
    if identity_id is None:
        return 0
    return int(
        await db.scalar(
            select(func.count())
            .select_from(CampaignItem)
            .join(Campaign, Campaign.id == CampaignItem.campaign_id)
            .where(
                Campaign.status == "active",
                CampaignItem.decision == "pending",
                CampaignItem.identity_id == identity_id,
                CampaignItem.self_review_locked.is_(True),
            )
        )
        or 0
    )


# -------------------------------------------------------------------------------------------
# Overrides
# ------------------------------------------------------------------------------------------


async def request_override(
    db: AsyncSession,
    *,
    reference_type: str,
    reference_id: int,
    requested_for_identity_id: int | None,
    reason: str,
    actor: str,
    actor_identity_id: int | None,
    is_admin: bool,
    ip_address: str | None = None,
) -> SelfApprovalOverride:
    """File an override request. The requester must be the locked person or an admin."""
    if not (reason or "").strip():
        raise IndependenceError(400, "A reason is required to request an override")
    if reference_type not in ("campaign_item", "access_request_approval"):
        raise IndependenceError(422, "Unsupported override reference type")
    existing = await db.scalar(
        select(SelfApprovalOverride).where(
            SelfApprovalOverride.reference_type == reference_type,
            SelfApprovalOverride.reference_id == reference_id,
        )
    )
    if existing is not None and existing.status == "pending":
        raise IndependenceError(409, "An override request for this item is already pending")
    if reference_type == "campaign_item":
        item = await db.get(CampaignItem, reference_id)
        if item is None:
            raise IndependenceError(404, "Review item not found")
        if not is_admin and actor_identity_id != item.identity_id:
            raise IndependenceError(
                403, "Only the person under review or an administrator can request an override"
            )
        target_identity = item.identity_id
    else:
        target_identity = requested_for_identity_id
    if existing is not None:
        # A decided request may be replaced by a new one (the ledger keeps one row per reference).
        await db.delete(existing)
        await db.flush()
    override = SelfApprovalOverride(
        reference_type=reference_type,
        reference_id=reference_id,
        requested_for_identity_id=target_identity,
        reason=reason.strip(),
        status="pending",
        requested_by=actor,
    )
    db.add(override)
    await db.flush()
    await append_audit(
        db,
        actor=actor,
        action="override.request",
        entity_type="self_approval_override",
        entity_id=override.id,
        details={
            "reference_type": reference_type,
            "reference_id": reference_id,
            "requested_for_identity_id": target_identity,
            "reason": override.reason,
        },
        ip_address=ip_address,
    )
    # Tell the administrators now (the scan continues the schedule).
    from app.services.policies import admins

    identity = await db.get(Identity, target_identity) if target_identity else None
    for admin in await admins(db):
        await notify_event(
            db,
            event_key="self_approval_override_pending",
            reference_type="self_approval_override",
            reference_id=override.id,
            recipient_identity=None,
            recipient_user=admin,
            context={
                "app_name": "Simplified-IAM",
                "identity_name": (identity.display_name or identity.username) if identity else "",
                "item_name": f"override #{override.id}",
                "source_name": "",
                "campaign_name": "",
                "due_date": "—",
                "pending_count": 1,
                "reason": override.reason,
            },
            link=action_link("self_approval_override", override.id),
            dedupe_extra=f"request-{admin.id}",
        )
    return override


async def _override_decided_body(db: AsyncSession, override: SelfApprovalOverride) -> str:
    """The inbox sentence for a decided override: what it was about, in the reader's words.

    ``access_request_approval`` → ``Your request for your self-approval override for "Sales
    team" (request #12) was approved.``; a campaign item → ``… in <campaign>``. Falls back to
    the humanised reference type when the row behind it is gone.
    """
    if override.reference_type == "access_request_approval":
        from app.models.access_profile import AccessProfile
        from app.models.requests import AccessRequest

        approval = await db.get(AccessRequestApproval, override.reference_id)
        request = await db.get(AccessRequest, approval.request_id) if approval else None
        profile = await db.get(AccessProfile, request.access_profile_id) if request else None
        if profile is not None:
            subject = f'your self-approval override for "{profile.name}" (request #{request.id})'
        elif request is not None:
            subject = f"your self-approval override for request #{request.id}"
        else:
            subject = "your self-approval override"
    elif override.reference_type == "campaign_item":
        item = await db.get(CampaignItem, override.reference_id)
        campaign = await db.get(Campaign, item.campaign_id) if item else None
        subject = (
            f"your self-review override in {campaign.name}"
            if campaign
            else "your self-review override"
        )
    else:
        kind = override.reference_type.replace("_", " ")
        subject = f"your self-approval override for {kind} #{override.reference_id}"
    sentence = f"Your request for {subject} was {override.status}."
    if override.decision_note:
        sentence += f" Note: {override.decision_note}"
    return sentence


async def decide_override(
    db: AsyncSession,
    override: SelfApprovalOverride,
    *,
    approve: bool,
    note: str | None,
    actor: str,
    actor_identity_id: int | None,
    is_admin: bool,
    ip_address: str | None = None,
) -> SelfApprovalOverride:
    """An administrator other than the person themselves approves or rejects the request."""
    if not is_admin:
        raise IndependenceError(403, "Only an administrator can decide an override")
    if override.status != "pending":
        raise IndependenceError(409, f"This override was already {override.status}")
    if actor_identity_id is not None and actor_identity_id == override.requested_for_identity_id:
        raise IndependenceError(403, "You cannot approve an override for your own access")
    override.status = "approved" if approve else "rejected"
    override.decided_by = actor
    override.decided_at = utcnow()
    override.decision_note = (note or "").strip() or None
    await db.flush()
    if approve and override.reference_type == "campaign_item":
        item = await db.get(CampaignItem, override.reference_id)
        if item is not None:
            item.override_id = override.id
            item.self_review_locked = False
    if override.reference_type == "access_request_approval":
        from app.services.requests.lifecycle import apply_override_decision

        await apply_override_decision(db, override, approve=approve, actor=actor)
    await append_audit(
        db,
        actor=actor,
        action="override.decide",
        entity_type="self_approval_override",
        entity_id=override.id,
        details={
            "reference_type": override.reference_type,
            "reference_id": override.reference_id,
            "decision": override.status,
            "note": override.decision_note,
        },
        ip_address=ip_address,
    )
    await close_all_for_reference(
        db, reference_type="self_approval_override", reference_id=override.id
    )
    # Notify the requester of the decision. The body names the thing the override is about
    # in the words the inbox reader knows (the access profile, the campaign) — never the
    # storage key of the reference (the bell shows this sentence, not the raw row).
    requester = await db.scalar(select(User).where(User.username == override.requested_by))
    if requester is not None:
        db.add(
            Notification(
                user_id=requester.id,
                kind="self_approval_override_decided",
                title=f"Override {override.status}: you may now decide"
                if approve
                else "Override rejected",
                body=await _override_decided_body(db, override),
                reference_type=override.reference_type,
                reference_id=str(override.reference_id),
                link=action_link(override.reference_type, override.reference_id),
            )
        )
    return override


async def list_overrides(
    db: AsyncSession,
    *,
    status: str | None = None,
    pending_first: bool = True,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[SelfApprovalOverride], int]:
    query = select(SelfApprovalOverride)
    count_query = select(func.count()).select_from(SelfApprovalOverride)
    if status:
        query = query.where(SelfApprovalOverride.status == status)
        count_query = count_query.where(SelfApprovalOverride.status == status)
    total = int(await db.scalar(count_query) or 0)
    order = [SelfApprovalOverride.id.desc()]
    if pending_first:
        order = [SelfApprovalOverride.status == "pending", *order]
    rows = (await db.execute(query.order_by(*order).limit(limit).offset(offset))).scalars().all()
    return list(rows), total


async def override_out(db: AsyncSession, override: SelfApprovalOverride) -> dict[str, Any]:
    identity = (
        await db.get(Identity, override.requested_for_identity_id)
        if override.requested_for_identity_id
        else None
    )
    campaign_id = None
    access_request_id = None
    identity_name = (identity.display_name or identity.username) if identity else None
    if override.reference_type == "access_request_approval":
        approval = await db.get(AccessRequestApproval, override.reference_id)
        access_request_id = approval.request_id if approval is not None else None
    if override.reference_type == "campaign_item":
        item = await db.get(CampaignItem, override.reference_id)
        if item is not None:
            campaign_id = item.campaign_id
            if identity is None:
                ref_identity = await db.get(Identity, item.identity_id)
                identity_name = (
                    ref_identity.display_name or ref_identity.username if ref_identity else None
                )
    return {
        "id": override.id,
        "reference_type": override.reference_type,
        "reference_id": override.reference_id,
        "campaign_id": campaign_id,
        "access_request_id": access_request_id,
        "requested_for_identity_id": override.requested_for_identity_id,
        "requested_for_name": identity_name,
        "reason": override.reason,
        "status": override.status,
        "requested_by": override.requested_by,
        "decided_by": override.decided_by,
        "decided_at": override.decided_at,
        "decision_note": override.decision_note,
        "created_at": override.created_at,
    }


async def reassign_items(
    db: AsyncSession,
    campaign: Campaign,
    items: list[CampaignItem],
    *,
    target_role: str,
    target_identity_id: int | None,
    reason: str,
    actor: str,
    actor_identity_id: int | None,
    is_admin: bool,
    ip_address: str | None = None,
) -> list[CampaignItem]:
    """Reassign items to manager / source owner / technician / other — never the reviewee."""
    if not items:
        raise IndependenceError(400, "Pick at least one item to reassign")
    if not (reason or "").strip():
        raise IndependenceError(400, "A reason is required to reassign a review")
    if target_role not in ("manager", "source_owner", "technician", "other"):
        raise IndependenceError(
            422, "target_role must be manager, source_owner, technician or other"
        )
    for item in items:
        if item.decision != "pending":
            raise IndependenceError(409, "Only pending items can be reassigned")
        if not is_admin:
            assignee = item.assignee_identity_id or campaign.reviewer_identity_id
            if assignee is None or assignee != actor_identity_id:
                raise IndependenceError(403, "You are not the assignee for this item")
    if target_role == "other":
        if target_identity_id is None:
            raise IndependenceError(400, "Pick an identity for 'other'")
        other = await db.get(Identity, target_identity_id)
        if other is None:
            raise IndependenceError(422, "That identity does not exist")
        if any(other.id == item.identity_id for item in items):
            raise IndependenceError(400, "A review cannot be assigned to the person under review")
    reassigned: list[CampaignItem] = []
    for item in items:
        identity = await db.get(Identity, item.identity_id)
        entitlement = await db.get(Entitlement, item.entitlement_id)
        source = await db.get(DataSource, entitlement.source_id) if entitlement else None

        resolution = await resolve_for_item(
            db,
            [target_role],
            identity=identity,
            source=source,
            exclude_identity_id=item.identity_id,
            other_identity_id=target_identity_id,
        )
        if not resolution.found or resolution.role == "administrator":
            raise IndependenceError(
                400, f"Nobody matches '{target_role}' for this item; pick another target"
            )
        if resolution.identity_id == item.identity_id:
            raise IndependenceError(400, "A review cannot be assigned to the person under review")
        previous = item.assignee_identity_id or campaign.reviewer_identity_id
        item.assignee_identity_id = resolution.identity_id
        item.reassigned_from_identity_id = previous
        item.reassigned_by = actor
        item.reassigned_at = utcnow()
        item.reassignment_reason = reason.strip()
        item.self_review_locked = False
        reassigned.append(item)
        await append_audit(
            db,
            actor=actor,
            action="review.reassign",
            entity_type="campaign_item",
            entity_id=item.id,
            details={
                "campaign_id": campaign.id,
                "from_identity_id": previous,
                "to_identity_id": item.assignee_identity_id,
                "to_role": resolution.role,
                "reason": reason.strip(),
            },
            ip_address=ip_address,
        )
        new_assignee = await db.get(Identity, item.assignee_identity_id)
        if new_assignee is not None:
            await notify_event(
                db,
                event_key="reassignment",
                reference_type="campaign_item",
                reference_id=item.id,
                recipient_identity=new_assignee,
                context={
                    "app_name": "Simplified-IAM",
                    "campaign_name": campaign.name,
                    "identity_name": identity.display_name or identity.username,
                    "item_name": entitlement.name if entitlement else "",
                    "source_name": source.name if source else "",
                    "due_date": campaign.due_at.isoformat() if campaign.due_at else "—",
                    "pending_count": len(items),
                    "reason": reason.strip(),
                },
                link=action_link("campaign_item", item.id, campaign_id=campaign.id),
                dedupe_extra=f"reassign-{item.id}-{item.reassigned_at.isoformat()}",
                track=False,
            )
    await db.flush()
    return reassigned


async def reassign_history(item: CampaignItem) -> dict[str, Any]:
    """The tooltip payload: who reassigned it, from whom, when and why."""
    return {
        "reassigned": bool(item.reassigned_at),
        "from_identity_id": item.reassigned_from_identity_id,
        "by": item.reassigned_by,
        "at": item.reassigned_at.isoformat() if item.reassigned_at else None,
        "reason": item.reassignment_reason,
    }


__all__ = [
    "AUTO_REASSIGN_REASON",
    "SELF_REVIEW_CODE",
    "IndependenceError",
    "apply_generation_rules",
    "approved_override_for",
    "decide_override",
    "ensure_can_decide_item",
    "ensure_item_independence",
    "is_self_review",
    "list_overrides",
    "locked_count",
    "override_out",
    "reassign_history",
    "reassign_items",
    "request_override",
]
