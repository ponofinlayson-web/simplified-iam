"""Event-context variables for notification templates (Phase K).

One resolver builds the role, structured and count keys every event context carries, so the
templates can name *who* is involved and show *what* is in scope. ``role_context`` returns
``dict[str, str | None]`` (``None`` = absent/unresolvable — the renderer turns that into
"not set" for the ``*_name`` keys and "" for the ``*_email`` keys); ``count_context`` returns
the total/decided/completion numbers; ``entitlements_table`` returns an ``(html, text)`` pair.

Keep this module pure of the policy/scan machinery (it only reads models + routing defaults)
so every ``_*_context`` builder and the ``notify_event`` callers share it.
"""

from __future__ import annotations

import html
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.access_profile import AccessProfile
from app.models.campaign import Campaign, CampaignItem
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.models.remediation import RemediationTask
from app.models.requests import AccessRequest, AccessRequestApproval
from app.models.routing import SelfApprovalOverride
from app.models.source import DataSource
from app.models.user import User

# ``*_name`` placeholders render the literal "not set" when the resolver returns None;
# every other placeholder keeps the empty-string behaviour (emails stay empty, not "not set").
ROLE_NAME_PLACEHOLDERS = frozenset(
    {
        "reviewer_name",
        "manager_name",
        "source_owner_name",
        "technician_name",
        "requester_name",
        "approver_names",
        "decided_by",
        "assignee_name",
    }
)

TABLE_CAP = 20


# --------------------------------------------------------------------------------------------
# Small read helpers
# --------------------------------------------------------------------------------------------


def _name(identity: Identity | None) -> str | None:
    return (identity.display_name or identity.username) if identity else None


def _email(identity: Identity | None) -> str | None:
    return identity.email if identity else None


async def _identity(db: AsyncSession, identity_id: int | None) -> Identity | None:
    if identity_id is None:
        return None
    return await db.get(Identity, identity_id)


async def _identity_for_user(db: AsyncSession, user_id: int | None) -> Identity | None:
    if user_id is None:
        return None
    user = await db.get(User, user_id)
    if user is None:
        return None
    if user.identity_id is not None:
        return await db.get(Identity, user.identity_id)
    return await db.scalar(select(Identity).where(Identity.username == user.username))


async def _identity_for_login(db: AsyncSession, login: str | None) -> Identity | None:
    if not login:
        return None
    user = await db.scalar(select(User).where(User.username == login))
    if user is not None:
        return await _identity_for_user(db, user.id)
    return await db.scalar(select(Identity).where(Identity.username == login))


async def _source(db: AsyncSession, source_id: int | None) -> DataSource | None:
    if source_id is None:
        return None
    return await db.get(DataSource, source_id)


async def _default_technician(db: AsyncSession) -> int | None:
    from app.services.routing import load_routing_settings

    settings = await load_routing_settings(db)
    return settings.default_technician_identity_id


def _empty_role_context() -> dict[str, str | None]:
    return {
        "reviewer_name": None,
        "reviewer_email": None,
        "manager_name": None,
        "manager_email": None,
        "source_owner_name": None,
        "source_owner_email": None,
        "technician_name": None,
        "technician_email": None,
        "requester_name": None,
        "requester_email": None,
        "approver_names": None,
        "approver_emails": None,
        "decided_by": None,
        "assignee_name": None,
        "assignee_email": None,
        "sources": None,
    }


async def _fill_source_roles(
    db: AsyncSession, ctx: dict[str, str | None], source: DataSource | None
) -> None:
    owner = await _identity(db, source.owner_identity_id) if source else None
    technician_id = (
        source.technician_identity_id if source else None
    ) or await _default_technician(db)
    technician = await _identity(db, technician_id)
    ctx["source_owner_name"] = _name(owner)
    ctx["source_owner_email"] = _email(owner)
    ctx["technician_name"] = _name(technician)
    ctx["technician_email"] = _email(technician)


async def _fill_manager(
    db: AsyncSession, ctx: dict[str, str | None], identity: Identity | None
) -> None:
    manager = await _identity(db, identity.manager_identity_id) if identity else None
    ctx["manager_name"] = _name(manager)
    ctx["manager_email"] = _email(manager)


# --------------------------------------------------------------------------------------------
# Per-reference-type role resolution
# --------------------------------------------------------------------------------------------


async def _campaign_pending_items(
    db: AsyncSession, campaign: Campaign, assignee_identity_id: int | None
) -> list[CampaignItem]:
    items = (
        (
            await db.execute(
                select(CampaignItem)
                .where(
                    CampaignItem.campaign_id == campaign.id, CampaignItem.decision == "pending"
                )
                .order_by(CampaignItem.id)
            )
        )
        .scalars()
        .all()
    )
    # The effective assignee is the per-item assignee when set, else the campaign reviewer —
    # the same rule ``campaign_service._assignee_matches`` applies to the review queue.
    effective = assignee_identity_id or campaign.reviewer_identity_id
    if effective is not None:
        items = [
            item
            for item in items
            if (item.assignee_identity_id or campaign.reviewer_identity_id) == effective
        ]
    return list(items)


async def _campaign_roles(
    db: AsyncSession,
    ctx: dict[str, str | None],
    campaign: Campaign,
    assignee_identity_id: int | None,
) -> None:
    effective = assignee_identity_id or campaign.reviewer_identity_id
    reviewer = await _identity(db, effective)
    ctx["reviewer_name"] = _name(reviewer)
    ctx["reviewer_email"] = _email(reviewer)
    ctx["assignee_name"] = _name(reviewer)
    ctx["assignee_email"] = _email(reviewer)
    items = await _campaign_pending_items(db, campaign, effective)
    if items:
        first = items[0]
        subject = await _identity(db, first.identity_id)
        await _fill_manager(db, ctx, subject)
        entitlement = await db.get(Entitlement, first.entitlement_id)
        source = await _source(db, entitlement.source_id) if entitlement else None
        await _fill_source_roles(db, ctx, source)
    ctx["sources"] = await _campaign_sources(db, campaign)


async def _campaign_item_roles(
    db: AsyncSession, ctx: dict[str, str | None], item: CampaignItem, campaign: Campaign | None
) -> None:
    reviewer_id = item.assignee_identity_id or (campaign.reviewer_identity_id if campaign else None)
    reviewer = await _identity(db, reviewer_id)
    ctx["reviewer_name"] = _name(reviewer)
    ctx["reviewer_email"] = _email(reviewer)
    ctx["assignee_name"] = _name(reviewer)
    ctx["assignee_email"] = _email(reviewer)
    subject = await _identity(db, item.identity_id)
    await _fill_manager(db, ctx, subject)
    entitlement = await db.get(Entitlement, item.entitlement_id)
    source = await _source(db, entitlement.source_id) if entitlement else None
    await _fill_source_roles(db, ctx, source)
    ctx["decided_by"] = item.decided_by
    ctx["sources"] = source.name if source else None


async def _task_roles(
    db: AsyncSession, ctx: dict[str, str | None], task: RemediationTask
) -> None:
    subject = await _identity(db, task.identity_id)
    await _fill_manager(db, ctx, subject)
    source = await _source(db, task.source_id)
    await _fill_source_roles(db, ctx, source)
    ctx["decided_by"] = task.decided_by
    assignee = await _identity(db, task.assignee_identity_id)
    ctx["assignee_name"] = _name(assignee)
    ctx["assignee_email"] = _email(assignee)
    ctx["sources"] = source.name if source else None
    # A grant task belongs to an access request: the requester is the requester of that request.
    if task.kind == "grant" and task.access_request_id is not None:
        request = await db.get(AccessRequest, task.access_request_id)
        if request is not None:
            requester = await _identity_for_user(db, request.requested_by_user_id)
            ctx["requester_name"] = _name(requester)
            ctx["requester_email"] = _email(requester)


async def _override_roles(
    db: AsyncSession, ctx: dict[str, str | None], override: SelfApprovalOverride
) -> None:
    requester = await _identity_for_login(db, override.requested_by)
    ctx["requester_name"] = _name(requester)
    ctx["requester_email"] = _email(requester)
    subject = await _identity(db, override.requested_for_identity_id)
    await _fill_manager(db, ctx, subject)
    ctx["decided_by"] = override.decided_by


async def _request_roles(
    db: AsyncSession, ctx: dict[str, str | None], request: AccessRequest
) -> None:
    recipient = await _identity(db, request.identity_id)
    await _fill_manager(db, ctx, recipient)
    source = await _source(db, request.source_id)
    await _fill_source_roles(db, ctx, source)
    requester = await _identity_for_user(db, request.requested_by_user_id)
    ctx["requester_name"] = _name(requester)
    ctx["requester_email"] = _email(requester)
    ctx["sources"] = source.name if source else None
    # The current approvers (only concrete identities; administrator fallback rows carry no name).
    rows = (
        (
            await db.execute(
                select(AccessRequestApproval).where(
                    AccessRequestApproval.request_id == request.id,
                    AccessRequestApproval.status == "pending",
                    AccessRequestApproval.assignee_identity_id.is_not(None),
                )
            )
        )
        .scalars()
        .all()
    )
    names: list[str] = []
    emails: list[str] = []
    for row in rows:
        approver = await _identity(db, row.assignee_identity_id)
        name = _name(approver)
        email = _email(approver)
        if name:
            names.append(name)
        if email:
            emails.append(email)
    ctx["approver_names"] = ", ".join(names) or None
    ctx["approver_emails"] = ", ".join(emails) or None
    # The fulfilment task's assignee when the request is approved.
    if request.fulfilment_task_id is not None:
        task = await db.get(RemediationTask, request.fulfilment_task_id)
        if task is not None:
            assignee = await _identity(db, task.assignee_identity_id)
            ctx["assignee_name"] = _name(assignee)
            ctx["assignee_email"] = _email(assignee)


async def _campaign_sources(db: AsyncSession, campaign: Campaign) -> str | None:
    scope = campaign.scope or {}
    source_ids = scope.get("source_ids") or []
    if scope.get("all_sources", True) and not source_ids:
        return "all sources"
    names: list[str] = []
    for source_id in source_ids:
        source = await _source(db, source_id)
        if source is not None:
            names.append(source.name)
    return ", ".join(names) or None


async def role_context(
    db: AsyncSession,
    *,
    reference_type: str,
    reference_id: int,
    campaign_id: int | None = None,
    assignee_identity_id: int | None = None,
) -> dict[str, str | None]:
    """Resolve the people in an event to ``{name: value-or-None}`` keys.

    ``None`` means the role is absent or unresolvable; the renderer applies "not set" to the
    ``*_name`` keys and "" to the rest.
    """
    ctx = _empty_role_context()
    if reference_type == "campaign":
        campaign = await db.get(Campaign, reference_id)
        if campaign is not None:
            await _campaign_roles(db, ctx, campaign, assignee_identity_id)
    elif reference_type == "campaign_item":
        item = await db.get(CampaignItem, reference_id)
        if item is not None:
            campaign = await db.get(Campaign, item.campaign_id)
            await _campaign_item_roles(db, ctx, item, campaign)
    elif reference_type == "remediation_task":
        task = await db.get(RemediationTask, reference_id)
        if task is not None:
            await _task_roles(db, ctx, task)
    elif reference_type == "self_approval_override":
        override = await db.get(SelfApprovalOverride, reference_id)
        if override is not None:
            await _override_roles(db, ctx, override)
    elif reference_type in ("access_request", "access_request_approval"):
        request = await db.get(AccessRequest, reference_id)
        if request is not None:
            await _request_roles(db, ctx, request)
    return ctx


# --------------------------------------------------------------------------------------------
# Counts
# --------------------------------------------------------------------------------------------


async def count_context(
    db: AsyncSession, *, reference_type: str, reference_id: int
) -> dict[str, int | float]:
    """``total_count`` / ``decided_count`` / ``completion_percent``.

    For a campaign these are the item stats (reusing the ``_stats`` maths); for a singleton
    reference (task / request / override / item) they are ``1 / decided-state / 0-or-100``.
    """
    if reference_type in ("campaign", "campaign_item"):
        campaign_id = reference_id
        if reference_type == "campaign_item":
            item = await db.get(CampaignItem, reference_id)
            if item is None:
                return {"total_count": 0, "decided_count": 0, "completion_percent": 0.0}
            campaign_id = item.campaign_id
        total = int(
            await db.scalar(
                select(func.count()).select_from(CampaignItem).where(
                    CampaignItem.campaign_id == campaign_id
                )
            )
            or 0
        )
        decided = int(
            await db.scalar(
                select(func.count())
                .select_from(CampaignItem)
                .where(
                    CampaignItem.campaign_id == campaign_id,
                    CampaignItem.decision != "pending",
                )
            )
            or 0
        )
        percent = round(100 * decided / total, 1) if total else 0.0
        return {"total_count": total, "decided_count": decided, "completion_percent": percent}
    # Singletons: decided when the reference is no longer open.
    decided = False
    if reference_type == "remediation_task":
        task = await db.get(RemediationTask, reference_id)
        decided = task is not None and task.status != "open"
    elif reference_type == "self_approval_override":
        override = await db.get(SelfApprovalOverride, reference_id)
        decided = override is not None and override.status != "pending"
    elif reference_type in ("access_request", "access_request_approval"):
        request = await db.get(AccessRequest, reference_id)
        decided = request is not None and request.status not in ("pending_override", "pending")
    elif reference_type == "campaign_item":
        item = await db.get(CampaignItem, reference_id)
        decided = item is not None and item.decision != "pending"
    return {
        "total_count": 1,
        "decided_count": 1 if decided else 0,
        "completion_percent": 100.0 if decided else 0.0,
    }


# --------------------------------------------------------------------------------------------
# Entitlements table (HTML + text)
# --------------------------------------------------------------------------------------------


async def _entitlement_rows(
    db: AsyncSession,
    *,
    reference_type: str,
    reference_id: int,
    assignee_identity_id: int | None,
) -> list[tuple[str, str, str, bool]]:
    """Return ``(entitlement_name, source_name, identity_name, privileged)`` rows in scope."""
    rows: list[tuple[str, str, str, bool]] = []

    async def add_entitlement(
        entitlement: Entitlement | None, identity: Identity | None, source: DataSource | None
    ) -> None:
        if entitlement is None:
            return
        rows.append(
            (
                entitlement.display_name or entitlement.name,
                source.name if source else "",
                _name(identity) or "",
                bool(entitlement.is_privileged),
            )
        )

    if reference_type in ("campaign", "campaign_item"):
        if reference_type == "campaign_item":
            item = await db.get(CampaignItem, reference_id)
            items = [item] if item is not None else []
            campaign = await db.get(Campaign, item.campaign_id) if item is not None else None
        else:
            campaign = await db.get(Campaign, reference_id)
            effective = assignee_identity_id or (
                campaign.reviewer_identity_id if campaign else None
            )
            items = (
                await _campaign_pending_items(db, campaign, effective)
                if campaign is not None
                else []
            )
        for item in items:
            entitlement = await db.get(Entitlement, item.entitlement_id)
            identity = await _identity(db, item.identity_id)
            source = await _source(db, entitlement.source_id) if entitlement else None
            await add_entitlement(entitlement, identity, source)
    elif reference_type == "remediation_task":
        task = await db.get(RemediationTask, reference_id)
        if task is not None:
            identity = await _identity(db, task.identity_id)
            source = await _source(db, task.source_id)
            if task.kind == "grant" and task.entitlements_json:
                for entry in task.entitlements_json:
                    rows.append(
                        (
                            str(entry.get("display_name") or entry.get("name") or ""),
                            source.name if source else "",
                            _name(identity) or "",
                            bool(entry.get("is_privileged")),
                        )
                    )
            else:
                entitlement = await db.get(Entitlement, task.entitlement_id)
                await add_entitlement(entitlement, identity, source)
    elif reference_type in ("access_request", "access_request_approval"):
        request = await db.get(AccessRequest, reference_id)
        if request is not None:
            identity = await _identity(db, request.identity_id)
            profile = await db.get(AccessProfile, request.access_profile_id)
            source = await _source(db, request.source_id)
            if profile is not None:
                for entitlement in profile.entitlements:
                    await add_entitlement(entitlement, identity, source)
    return rows


def _table_html(rows: list[tuple[str, str, str, bool]]) -> str:
    if not rows:
        return ""
    body = "".join(
        "<tr>"
        f"<td style='padding:4px 16px 4px 0'>{html.escape(name)}</td>"
        f"<td style='padding:4px 16px 4px 0'>{html.escape(source)}</td>"
        f"<td style='padding:4px 16px 4px 0'>{html.escape(identity)}</td>"
        f"<td style='padding:4px 0'>{'Yes' if privileged else '—'}</td>"
        "</tr>"
        for name, source, identity, privileged in rows
    )
    return (
        '<table style="border-collapse:collapse;font-size:13px;margin:8px 0 16px">'
        "<thead><tr>"
        "<th style='text-align:left;padding:4px 16px 4px 0;color:#475569'>Entitlement</th>"
        "<th style='text-align:left;padding:4px 16px 4px 0;color:#475569'>Source</th>"
        "<th style='text-align:left;padding:4px 16px 4px 0;color:#475569'>Identity</th>"
        "<th style='text-align:left;padding:4px 0;color:#475569'>Privileged</th>"
        "</tr></thead><tbody>"
        f"{body}</tbody></table>"
    )


def _table_text(rows: list[tuple[str, str, str, bool]]) -> str:
    return "\n".join(
        f"{name} — {source} — {identity} — {'Yes' if privileged else '—'}"
        for name, source, identity, privileged in rows
    )


async def entitlements_table(
    db: AsyncSession,
    *,
    reference_type: str,
    reference_id: int,
    assignee_identity_id: int | None = None,
) -> tuple[str, str]:
    """Return ``(html, text)`` for the entitlements in scope, capped at 20 rows + "and N more"."""
    rows = await _entitlement_rows(
        db, reference_type=reference_type, reference_id=reference_id,
        assignee_identity_id=assignee_identity_id,
    )
    more = len(rows) - TABLE_CAP
    shown = rows[:TABLE_CAP]
    html_out = _table_html(shown)
    text_out = _table_text(shown)
    if more > 0:
        suffix = f"and {more} more"
        html_out += f'<p style="font-size:13px;color:#64748b;margin:0 0 16px">{suffix}</p>'
        text_out += f"\n{suffix}"
    return html_out, text_out


async def build_event_context(
    db: AsyncSession,
    *,
    reference_type: str,
    reference_id: int,
    campaign_id: int | None = None,
    assignee_identity_id: int | None = None,
    base: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The full event context: ``base`` + the role, count and structured variables."""
    role = await role_context(
        db,
        reference_type=reference_type,
        reference_id=reference_id,
        campaign_id=campaign_id,
        assignee_identity_id=assignee_identity_id,
    )
    counts = await count_context(db, reference_type=reference_type, reference_id=reference_id)
    table_html, table_text = await entitlements_table(
        db,
        reference_type=reference_type,
        reference_id=reference_id,
        assignee_identity_id=assignee_identity_id,
    )
    return {
        **(base or {}),
        **role,
        **counts,
        "entitlements_table": table_text,
        "entitlements_table_html": table_html,
    }
