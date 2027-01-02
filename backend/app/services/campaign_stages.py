"""Phase P: the multi-stage campaign engine.

A campaign with ``campaign_stages`` rows is multi-stage; an empty set means the legacy
single-stage flow, which this module never touches (the back-compat contract: campaigns without
stage rows behave byte-for-byte as before, and the existing decision path in
``campaign_service.decide_item`` runs unchanged).

Traversal semantics (per the phase brief):

- A **revoke at any stage wins immediately**: the item's existing ``decision`` becomes
  ``"revoked"`` and the *existing* revocation path (remediation task, audit, reminder close) runs
  from ``campaign_service.decide_item`` — there is no second revocation machinery.
- An **approve advances** ``current_stage`` and creates the next stage's ``pending`` decision row
  with the resolved reviewer, who is notified through the one-off ``campaign_stage_ready`` event.
- A stage whose reviewer cannot be resolved is **skipped**: an audited decision row
  (``decision="skipped"``, ``comment="stage_skipped: no_reviewer"``) and fall-through to the next
  stage. If the final stage cannot resolve, the campaign ``reviewer_identity_id`` decides.
- Approval at the final stage completes the item (existing completion semantics).
- No auto-approvals, ever.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.campaign import Campaign, CampaignItem
from app.models.campaign_stages import (
    STAGE_DECISIONS,
    STAGE_KINDS,
    CampaignItemDecision,
    CampaignStage,
)
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.models.mixins import utcnow
from app.models.source import DataSource
from app.services.campaign_errors import CampaignError

logger = logging.getLogger("simplified-iam.campaign_stages")

# The audit ``action`` for an unresolvable stage (the brief's ``campaign.stage_skipped`` row).
STAGE_SKIPPED_ACTION = "campaign.stage_skipped"

_STAGE_LABELS = {
    "manager": "manager",
    "entitlement_owner": "entitlement owner",
    "source_owner": "source owner",
}

# The audit comment carried by a skipped stage's decision row.
NO_REVIEWER_COMMENT = "stage_skipped: no_reviewer"


def stage_label(kind: str | None) -> str:
    """The human label for a stage kind (email ``{stage_name}`` variable, UI)."""
    if kind is None:
        return "review"
    return _STAGE_LABELS.get(kind, kind.replace("_", " "))


def is_multi_stage(campaign: Campaign) -> bool:
    """True when the campaign has stage rows (the engine engages only then)."""
    return bool(campaign.stages)


def validate_stages(kinds: list[str]) -> None:
    """Validate a stage list; an empty list means the legacy single-stage flow and is valid.

    A non-empty list must be well-formed: at most 20 stages, every kind known, no kind twice
    (a repeated reviewer stage would decide the same access twice with no added accountability).
    """
    if not kinds:
        return
    if len(kinds) > 20:
        raise CampaignError(422, "A campaign supports at most 20 stages")
    seen: set[str] = set()
    for kind in kinds:
        if kind not in STAGE_KINDS:
            raise CampaignError(422, f"Unknown stage kind: {kind}")
        if kind in seen:
            raise CampaignError(422, f"Duplicate stage kind: {kind}")
        seen.add(kind)


def replace_stages(campaign: Campaign, kinds: list[str]) -> None:
    """Set the campaign's stages from an ordered list of kinds (drafts only; caller checks)."""
    campaign.stages = [
        CampaignStage(position=position, kind=kind) for position, kind in enumerate(kinds, start=1)
    ]


async def resolve_stage_reviewer(
    db: AsyncSession, item: CampaignItem, stage: CampaignStage | None
) -> int | None:
    """Resolve the identity that reviews this item at this stage.

    ``manager`` → the item identity's manager; ``entitlement_owner`` → the entitlement's owner
    (falling back to the source's owner); ``source_owner`` → the source's owner. ``None`` means
    the stage cannot resolve for this item and must be skipped.
    """
    if stage is None:
        return None
    if stage.kind == "manager":
        identity = await db.get(Identity, item.identity_id)
        return identity.manager_identity_id if identity else None
    entitlement = await db.get(Entitlement, item.entitlement_id)
    if entitlement is None:
        return None
    if stage.kind == "entitlement_owner" and entitlement.owner_identity_id is not None:
        return entitlement.owner_identity_id
    return await _source_owner(db, entitlement.source_id)


async def _source_owner(db: AsyncSession, source_id: int) -> int | None:
    source = await db.get(DataSource, source_id)
    return source.owner_identity_id if source else None


async def stage_decision(
    db: AsyncSession, item: CampaignItem, position: int
) -> CampaignItemDecision | None:
    """The (unique) decision row for one stage of an item, or None."""
    return await db.scalar(
        select(CampaignItemDecision).where(
            CampaignItemDecision.item_id == item.id,
            CampaignItemDecision.stage_position == position,
        )
    )


async def ensure_stage_decision(
    db: AsyncSession, campaign: Campaign, item: CampaignItem, position: int
) -> CampaignItemDecision:
    """Get or create the decision row for (item, position); reviewers resolve on creation."""
    row = await stage_decision(db, item, position)
    if row is not None:
        return row
    stage = next((s for s in campaign.stages if s.position == position), None)
    reviewer_id = await resolve_stage_reviewer(db, item, stage)
    # An unresolvable final stage still names the campaign reviewer: accountability never drops.
    if reviewer_id is None and stage is not None and stage.position == len(campaign.stages):
        reviewer_id = campaign.reviewer_identity_id
    row = CampaignItemDecision(
        item_id=item.id,
        stage_position=position,
        decision="pending",
        reviewer_identity_id=reviewer_id,
    )
    db.add(row)
    await db.flush()
    return row


async def seed_stage_decisions(db: AsyncSession, campaign: Campaign) -> int:
    """Create the pending decision row for every active item's current stage (called on start).

    An item whose stage cannot resolve keeps its pending row with ``reviewer=None``; the decision
    path skips it audited on the next interaction. Returns the number of items seeded.
    """
    if not campaign.stages:
        return 0
    items = (
        (await db.execute(select(CampaignItem).where(CampaignItem.campaign_id == campaign.id)))
        .scalars()
        .all()
    )
    for item in items:
        await ensure_stage_decision(
            db, campaign, item, min(item.current_stage, len(campaign.stages))
        )
    return len(items)


async def resolve_current_reviewer(
    db: AsyncSession, campaign: Campaign, item: CampaignItem
) -> int | None:
    """The reviewer who acts on the item now: its current stage's reviewer.

    Falls back to the campaign reviewer for a legacy campaign and when the stage row has no
    resolved reviewer (the final-stage fallback). ``None`` only when nobody is accountable.
    """
    if not campaign.stages:
        return item.assignee_identity_id or campaign.reviewer_identity_id
    row = await stage_decision(db, item, item.current_stage)
    if row is not None and row.reviewer_identity_id is not None:
        return row.reviewer_identity_id
    return campaign.reviewer_identity_id


async def decide_at_stage(
    db: AsyncSession,
    campaign: Campaign,
    item: CampaignItem,
    *,
    decision: str,
    comment: str | None,
    actor: str,
) -> dict[str, Any]:
    """Record a stage decision and drive the traversal; returns the audit extras.

    Called from ``campaign_service.decide_item`` **only when the campaign is multi-stage**. The
    item-level columns (``decision``/``comment``/``decided_at``/``decided_by``) keep mirroring the
    *final* state: ``revoked`` at any stage sets them and fires the existing revocation path;
    ``approved`` sets them only when the item completes (last stage approved or every later stage
    skipped for lack of a reviewer), so campaign metrics, exports and reports keep their meaning.

    A stage whose reviewer cannot be resolved is skipped audited (``campaign.stage_skipped``
    semantics: the decision row reads ``skipped`` / ``stage_skipped: no_reviewer``) and the item
    falls through — including chained skips — before the decision lands.
    """
    if decision not in ("approved", "revoked"):
        raise CampaignError(400, "Stage decisions are approve or revoke")
    stages = campaign.stages

    # Fall through every currently-unresolvable stage before the decision lands.
    extras: dict[str, Any] = {"advanced": False, "stage_position": None, "stage_kind": None}
    position = min(item.current_stage, len(stages))
    while position <= len(stages):
        row = await ensure_stage_decision(db, campaign, item, position)
        if row.decision == "pending" and row.reviewer_identity_id is not None:
            break
        if row.decision != "pending" or position == len(stages):
            # Already decided (defensive) or the final fallback row: the decision lands here.
            break
        # The stage reviewer is unresolvable (row pending, reviewer None): skip it audited and
        # fall through, exactly like a skip met later in the traversal.
        row.decision = "skipped"
        row.comment = NO_REVIEWER_COMMENT
        row.decided_at = utcnow()
        row.decided_by = actor
        await db.flush()
        from app.services.audit_service import append_audit  # noqa: PLC0415

        await append_audit(
            db,
            actor=actor,
            action=STAGE_SKIPPED_ACTION,
            entity_type="campaign_item",
            entity_id=item.id,
            details={
                "campaign_id": campaign.id,
                "stage_position": position,
                "reason": "no_reviewer",
            },
        )
        extras.setdefault("stage_skipped", []).append(position)
        position += 1
        item.current_stage = position
        await db.flush()
    item.current_stage = position
    extras["stage_position"] = position
    extras["stage_kind"] = _stage_kind(stages, position)

    row = await ensure_stage_decision(db, campaign, item, position)
    row.decision = decision
    row.comment = (comment or "").strip() or None
    row.decided_at = utcnow()
    row.decided_by = actor
    await db.flush()

    if decision == "revoked":
        return extras
    if position >= len(stages):
        # Final-stage approval completes the item: mirror the item-level columns now, so the
        # caller's "still travelling" branch does not swallow the completion (metrics, exports
        # and the campaign auto-complete keep their meaning).
        item.decision = "approved"
        item.comment = (comment or "").strip() or None
        item.decided_at = utcnow()
        item.decided_by = actor
        await db.flush()
        return extras

    # Approve: advance; skip audited through any unresolvable later stages.
    next_position = position + 1
    item.current_stage = next_position
    await db.flush()
    return await _advance_after_approval(
        db, campaign, item, from_position=next_position, actor=actor, extras=extras
    )


async def _advance_after_approval(
    db: AsyncSession,
    campaign: Campaign,
    item: CampaignItem,
    *,
    from_position: int,
    actor: str,
    extras: dict[str, Any],
) -> dict[str, Any]:
    """Create the next stage's pending row, notify its reviewer, or keep skipping."""
    stages = campaign.stages
    position = from_position
    while position <= len(stages):
        row = await ensure_stage_decision(db, campaign, item, position)
        if row.reviewer_identity_id is not None:
            item.current_stage = position
            await db.flush()
            await _notify_stage_ready(db, campaign, item, row, stages)
            extras["advanced"] = True
            return extras
        if position == len(stages):
            # Even the final fallback row has no reviewer: nobody is accountable — the campaign
            # reviewer's approval stands and the item completes (never left pending forever).
            item.decision = "approved"
            item.comment = None
            item.decided_at = utcnow()
            item.decided_by = actor
            await db.flush()
            extras["completed_by_campaign_reviewer"] = True
            return extras
        row.decision = "skipped"
        row.comment = NO_REVIEWER_COMMENT
        row.decided_at = utcnow()
        row.decided_by = actor
        await db.flush()
        extras.setdefault("stage_skipped", []).append(position)
        position += 1
    item.current_stage = min(position, len(stages))
    await db.flush()
    return extras


def _stage_kind(stages: list[CampaignStage], position: int) -> str | None:
    for stage in stages:
        if stage.position == position:
            return stage.kind
    return None


async def _notify_stage_ready(
    db: AsyncSession,
    campaign: Campaign,
    item: CampaignItem,
    row: CampaignItemDecision,
    stages: list[CampaignStage],
) -> None:
    """Queue the one-off ``campaign_stage_ready`` event for the next stage's reviewer.

    Mail is best-effort everywhere else in campaigns; a notification problem must never undo the
    decision, so failures are logged and swallowed here.
    """
    from app.services.policies import action_link, notify_event

    stage = next((s for s in stages if s.position == row.stage_position), None)
    reviewer_id = row.reviewer_identity_id
    reviewer = await db.get(Identity, reviewer_id) if reviewer_id else None
    if reviewer is None:
        return
    entitlement = await db.get(Entitlement, item.entitlement_id)
    context = {
        "campaign_name": campaign.name,
        "campaign_id": campaign.id,
        "due_date": campaign.due_at.isoformat() if campaign.due_at else "—",
        "stage_name": stage_label(stage.kind if stage else None),
        "item_name": (entitlement.display_name or entitlement.name) if entitlement else "access",
        "recipient_name": reviewer.display_name or reviewer.username,
    }
    try:
        await notify_event(
            db,
            event_key="campaign_stage_ready",
            reference_type="campaign_item",
            reference_id=item.id,
            recipient_identity=reviewer,
            context=context,
            link=action_link("campaign_item", item.id, campaign_id=campaign.id),
            campaign_id=campaign.id,
            dedupe_extra=f"stage-{row.stage_position}",
        )
    except Exception:
        logger.exception("Could not queue the stage-ready notification for item %s", item.id)


async def stage_rows_for_item(db: AsyncSession, item_id: int) -> list[CampaignItemDecision]:
    """All decision rows of an item, ordered by stage position (for audit details + UI)."""
    return list(
        (
            await db.execute(
                select(CampaignItemDecision)
                .where(CampaignItemDecision.item_id == item_id)
                .order_by(CampaignItemDecision.stage_position)
            )
        )
        .scalars()
        .all()
    )


def assert_stage_permission(
    campaign: Campaign,
    item: CampaignItem,
    stage_row: CampaignItemDecision | None,
    *,
    actor_identity_id: int | None,
    is_admin: bool,
) -> None:
    """The actor must be the current stage's reviewer (or the campaign reviewer) or an admin."""
    if is_admin:
        return
    if not campaign.stages:
        return
    allowed = {
        stage_row.reviewer_identity_id if stage_row else None,
        campaign.reviewer_identity_id,
    }
    if actor_identity_id is None or actor_identity_id not in allowed:
        raise CampaignError(403, "You are not the reviewer for this stage")


__all__ = [
    "NO_REVIEWER_COMMENT",
    "STAGE_DECISIONS",
    "STAGE_KINDS",
    "STAGE_SKIPPED_ACTION",
    "assert_stage_permission",
    "decide_at_stage",
    "ensure_stage_decision",
    "is_multi_stage",
    "replace_stages",
    "resolve_current_reviewer",
    "resolve_stage_reviewer",
    "seed_stage_decisions",
    "stage_decision",
    "stage_label",
    "stage_rows_for_item",
    "validate_stages",
]
