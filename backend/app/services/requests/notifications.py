"""Mail and in-app notifications of access requests.

First notices and repeats come from Run 1's policies (``access_request_approval_pending`` and
``access_request_fulfilment_pending``, seeded there): a reminder state per recipient keeps the
schedule and closes when somebody acts. The outcomes (approved / rejected / cancelled /
fulfilled) are one-off events rendered through Phase G's templates module with the action link.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.access_profile import AccessProfile
from app.models.identity import Identity
from app.models.remediation import RemediationTask
from app.models.requests import AccessRequest
from app.models.source import DataSource
from app.models.user import User
from app.services.policies import action_link
from app.services.requests.common import name_of, requester_identity
from app.services.requests.routing import RouteStep

OUTCOME_SUBJECTS = {
    "request_approved": "Approved: {item_name} for {identity_name}",
    "request_rejected": "Rejected: {item_name} for {identity_name}",
    "request_cancelled": "Cancelled: {item_name} for {identity_name}",
    "request_fulfilled": "Granted: {item_name} for {identity_name}",
    "request_activated": "Active now: {item_name} for {identity_name}",
    "request_expired": "Expired: {item_name} for {identity_name}",
}


def _when(value: Any) -> str:
    """A readable, UTC-naive timestamp for the window placeholders (empty when unset)."""
    if value is None:
        return ""
    if hasattr(value, "strftime"):
        return value.strftime("%Y-%m-%d %H:%M UTC")
    return str(value)


async def _context(
    db: AsyncSession, request: AccessRequest, *, reason: str | None = None
) -> dict[str, Any]:
    recipient = await db.get(Identity, request.identity_id)
    profile = await db.get(AccessProfile, request.access_profile_id)
    source = await db.get(DataSource, request.source_id)
    return {
        "app_name": "Simplified-IAM",
        "identity_name": name_of(recipient),
        "item_name": profile.name if profile else "",
        "source_name": source.name if source else "",
        "campaign_name": "",
        "due_date": "—",
        "pending_count": 1,
        "reason": reason if reason is not None else (request.justification or ""),
        "starts_at": _when(request.starts_at),
        "expires_at": _when(request.expires_at),
    }


async def notify_approvers(
    db: AsyncSession,
    request: AccessRequest,
    *,
    steps: list[RouteStep],
    skip_locked: bool = True,
) -> None:
    """First notice + reminder schedule for every approver (``skip_locked``: no mail to a
    locked person — the override request already went to the administrators)."""
    from app.models.access_profile import AccessProfile
    from app.services.policies import admins, notify_event, profile_repeat, user_for_identity

    context = await _context(db, request)
    link = action_link("access_request_approval", request.id)
    profile = await db.get(AccessProfile, request.access_profile_id)
    repeat = profile_repeat(profile.reminder_policy if profile else None)
    for step in steps:
        if step.locked and skip_locked:
            continue
        if step.assignee_identity_id is None:
            for admin in await admins(db):
                await notify_event(
                    db,
                    event_key="access_request_approval_pending",
                    reference_type="access_request",
                    reference_id=request.id,
                    recipient_identity=None,
                    recipient_user=admin,
                    context=context,
                    link=link,
                    dedupe_extra=f"approval-{admin.id}",
                    repeat_override=repeat,
                )
            continue
        await notify_event(
            db,
            event_key="access_request_approval_pending",
            reference_type="access_request",
            reference_id=request.id,
            recipient_identity=await db.get(Identity, step.assignee_identity_id),
            recipient_user=await user_for_identity(db, step.assignee_identity_id),
            context=context,
            link=link,
            dedupe_extra=f"approval-{step.assignee_identity_id}",
            repeat_override=repeat,
        )
    await db.flush()


async def notify_reassignment(
    db: AsyncSession, request: AccessRequest, row: Any, *, reason: str
) -> None:
    """The new assignee is told the approval is theirs now (one-shot, like review reassignment)."""
    from app.services.policies import notify_event, user_for_identity

    if row.assignee_identity_id is None:
        return
    await notify_event(
        db,
        event_key="access_request_approval_pending",
        reference_type="access_request",
        reference_id=request.id,
        recipient_identity=await db.get(Identity, row.assignee_identity_id),
        recipient_user=await user_for_identity(db, row.assignee_identity_id),
        context=await _context(db, request, reason=reason),
        link=action_link("access_request_approval", request.id),
        dedupe_extra=f"reassign-{row.id}-{row.reassigned_at.isoformat()}",
        track=False,
    )


async def notify_fulfilment(
    db: AsyncSession, task: RemediationTask, request: AccessRequest
) -> None:
    """Tell the task assignee (or every administrator) that an approved request waits."""
    from app.models.access_profile import AccessProfile
    from app.services.policies import admins, notify_event, profile_repeat, user_for_identity

    context = await _context(db, request)
    link = action_link("remediation_task", task.id)
    profile = await db.get(AccessProfile, request.access_profile_id)
    repeat = profile_repeat(profile.reminder_policy if profile else None)
    if task.assignee_identity_id is None:
        for admin in await admins(db):
            await notify_event(
                db,
                event_key="access_request_fulfilment_pending",
                reference_type="remediation_task",
                reference_id=task.id,
                recipient_identity=None,
                recipient_user=admin,
                context=context,
                link=link,
                dedupe_extra=f"grant-{admin.id}",
                repeat_override=repeat,
            )
        return
    await notify_event(
        db,
        event_key="access_request_fulfilment_pending",
        reference_type="remediation_task",
        reference_id=task.id,
        recipient_identity=await db.get(Identity, task.assignee_identity_id),
        recipient_user=await user_for_identity(db, task.assignee_identity_id),
        context=context,
        link=link,
        dedupe_extra=f"grant-{task.assignee_identity_id}",
        repeat_override=repeat,
    )


async def notify_outcome(db: AsyncSession, request: AccessRequest, *, event_key: str) -> None:
    """One-off mail + in-app notification to the recipient and the requester (deduped)."""
    from app.services.email.outbox import notify
    from app.services.policies import _in_app, recipient_name, render_text

    recipient = await db.get(Identity, request.identity_id)
    requester = await db.get(User, request.requested_by_user_id)
    requester_ident = await requester_identity(db, request)
    subject_template = OUTCOME_SUBJECTS[event_key]
    intro_template = _outcome_intro(event_key)
    link = action_link("access_request", request.id)
    context = await _context(db, request)
    targets: list[tuple[Identity | None, User | None]] = []
    if recipient is not None:
        targets.append((recipient, None))
    if requester is not None:
        targets.append((None, requester))
    seen: set[int] = set()
    notified_users: set[int] = set()
    for identity, user in targets:
        key = user.id if user is not None else -(identity.id if identity else 0)
        if key in seen:
            continue
        # The requester who is also the recipient gets one message, addressed as the identity.
        if (
            user is not None
            and identity is None
            and recipient is not None
            and requester_ident is not None
            and requester_ident.id == recipient.id
        ):
            continue
        seen.add(key)
        rendered = render_text(
            subject_template,
            intro_template,
            {
                **context,
                "recipient_name": recipient_name(identity, user) or "there",
                "occurrence": 1,
            },
        )
        target = user or identity
        if target is not None:
            await notify(
                db,
                target,
                "policy_message",
                {
                    **context,
                    "intro": rendered.intro,
                    "intro_html": rendered.intro_html,
                    "subject": rendered.subject,
                    "link": link,
                    "occurrence": 1,
                },
                reference_type="access_request",
                reference_id=request.id,
                dedupe_extra=f"{event_key}-{key}",
                respect_settings=False,
            )
        # The bell entry follows the login, whoever was addressed (identity or user).
        from app.services.policies import user_for_identity

        inbox_user = user or (await user_for_identity(db, identity.id) if identity else None)
        if inbox_user is not None and inbox_user.id not in notified_users:
            notified_users.add(inbox_user.id)
            await _in_app(
                db,
                user=inbox_user,
                kind=event_key,
                title=rendered.subject,
                body=rendered.intro,
                reference_type="access_request",
                reference_id=request.id,
                link=link,
            )
    await db.flush()


def _outcome_intro(event_key: str) -> str:
    return {
        "request_approved": (
            "Hello {recipient_name}, the access request for {item_name} was approved and is "
            "waiting to be granted."
        ),
        "request_rejected": (
            "Hello {recipient_name}, the access request for {item_name} was rejected.{reason}"
        ),
        "request_cancelled": (
            "Hello {recipient_name}, the access request for {item_name} was cancelled."
        ),
        "request_fulfilled": (
            "Hello {recipient_name}, {item_name} was granted. You now hold every entitlement "
            "of the profile."
        ),
        "request_activated": ("Hello {recipient_name}, access to {item_name} is now active."),
        "request_expired": (
            "Hello {recipient_name}, the access window for {item_name} ended; revocation is open."
        ),
    }[event_key]
