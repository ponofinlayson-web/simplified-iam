"""Bounded automation rules (Phase L): matching, actions, evaluation and dry-run.

A rule is a fixed enum pick for its event type, condition and action — no scripting. The live
engine (:func:`evaluate_pending`) and the dry-run editor (:func:`dry_run`) share the *exact*
matcher (:func:`rule_for`) and the *exact* action-description builder (:func:`action_description`),
so the preview is what the engine would do.

``evaluate_pending`` runs on the leased scheduler job (or the on-demand endpoint) and fires each
unprocessed event **once** (the ``automation_runs`` unique ``event_id`` is the fire-once ledger).
One failing action never blocks the sweep.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.models.account import Account
from app.models.automation import (
    AUTOMATION_ACTIONS,
    AUTOMATION_CONDITIONS,
    AUTOMATION_EVENT_TYPES,
    AUTOMATION_TASK_KINDS,
    DEFAULT_AUTOMATION_RULES,
    NOTIFY_ROLES,
    AutomationRule,
    AutomationRun,
)
from app.models.entitlement import Entitlement
from app.models.identity import LIFECYCLE_STATES, Identity
from app.models.lifecycle import LifecycleEvent
from app.models.mixins import utcnow
from app.models.source import DataSource
from app.models.user import User

logger = logging.getLogger("simplified-iam.automation")

# ``always`` is the least-specific condition; every other condition is "explicit" and equally
# specific, so most-specific-wins reduces to "explicit > always, then lowest id".
SPECIFICITY = {
    condition: (0 if condition == "always" else 1) for condition in AUTOMATION_CONDITIONS
}

# Default ``task`` kind when the rule's action_config does not name one (bounded by event type).
DEFAULT_TASK_KIND = {
    "joiner": "review",
    "mover": "review",
    "leaver": "remove",
    "access_granted": "review",
    "access_removed": "remove",
}


async def seed_default_rules(db: AsyncSession) -> int:
    """Seed the three default rules when the table is empty (never clobbers operator edits)."""
    count = int(await db.scalar(select(func.count()).select_from(AutomationRule)) or 0)
    if count > 0:
        return 0
    for event_type, action, action_config in DEFAULT_AUTOMATION_RULES:
        db.add(
            AutomationRule(
                name=f"Default {event_type} rule",
                event_type=event_type,
                condition="always",
                condition_value=None,
                action=action,
                action_config=dict(action_config),
                enabled=True,
            )
        )
    await db.flush()
    return len(DEFAULT_AUTOMATION_RULES)


def _contains_crlf(value: Any) -> bool:
    """True when any string anywhere in a (possibly nested) value carries CR or LF.

    A ``str()``/``repr()`` of the structure escapes newlines to ``\\n``, so this walks the
    values themselves (header injection / log-forging guard).
    """
    if isinstance(value, str):
        return "\r" in value or "\n" in value
    if isinstance(value, dict):
        return any(_contains_crlf(v) for v in value.values())
    if isinstance(value, (list, tuple, set)):
        return any(_contains_crlf(v) for v in value)
    return False


# --------------------------------------------------------------------------------------------
# Validation (shared by the router and the dry-run draft path)
# --------------------------------------------------------------------------------------------


def validate_rule_payload(
    *,
    event_type: str,
    condition: str,
    condition_value: dict[str, Any] | None,
    action: str,
    action_config: dict[str, Any] | None,
) -> str | None:
    """Return an error sentence when a rule payload is invalid, else ``None``.

    Every field is enum-bounded and every condition/action carries the exact shape its value
    needs. No CR/LF in any string (header injection / log forging).
    """
    if event_type not in AUTOMATION_EVENT_TYPES:
        return f"event_type must be one of {', '.join(AUTOMATION_EVENT_TYPES)}"
    if condition not in AUTOMATION_CONDITIONS:
        return f"condition must be one of {', '.join(AUTOMATION_CONDITIONS)}"
    if action not in AUTOMATION_ACTIONS:
        return f"action must be one of {', '.join(AUTOMATION_ACTIONS)}"

    config = action_config or {}
    if _contains_crlf(config):
        return "action_config must not contain line breaks"
    if condition_value is not None and _contains_crlf(condition_value):
        return "condition_value must not contain line breaks"

    # Condition value shapes.
    cv = condition_value
    if condition == "always":
        if cv not in (None, {}):
            return "condition 'always' takes no condition_value"
    elif condition == "source":
        if not isinstance(cv, dict) or not isinstance(cv.get("source_id"), int):
            return "condition 'source' needs {\"source_id\": int}"
    elif condition == "department":
        if (
            not isinstance(cv, dict)
            or not isinstance(cv.get("departments"), list)
            or not all(isinstance(item, str) for item in cv["departments"])
        ):
            return "condition 'department' needs {\"departments\": [str]}"
    elif condition == "account_type":
        if not isinstance(cv, dict) or cv.get("account_type") not in ("person", "service"):
            return 'condition \'account_type\' needs {"account_type": "person"|"service"}'
    elif condition == "privileged":
        if not isinstance(cv, dict) or not isinstance(cv.get("privileged"), bool):
            return "condition 'privileged' needs {\"privileged\": bool}"
    elif condition == "lifecycle_state" and (
        not isinstance(cv, dict)
        or not isinstance(cv.get("states"), list)
        or not all(item in LIFECYCLE_STATES for item in cv["states"])
    ):
        return f"condition 'lifecycle_state' needs {{\"states\": [str]}} of {LIFECYCLE_STATES}"

    # Action config shapes.
    if action == "notify":
        key = config.get("template_event_key", "lifecycle_event")
        if not isinstance(key, str) or not key:
            return "action 'notify' needs {\"template_event_key\": str}"
        recipients = config.get("recipients")
        if recipients is not None:
            if not isinstance(recipients, list):
                return "action 'notify' recipients must be a list"
            for entry in recipients:
                if not isinstance(entry, dict) or entry.get("type") not in ("role", "identity"):
                    return (
                        'action \'notify\' recipient entries need {"type": "role"|"identity", ...}'
                    )
                if entry.get("type") == "role" and entry.get("role") not in NOTIFY_ROLES:
                    return f"action 'notify' role must be one of {', '.join(NOTIFY_ROLES)}"
                if entry.get("type") == "identity" and not isinstance(
                    entry.get("identity_id"), int
                ):
                    return "action 'notify' identity recipient needs {\"identity_id\": int}"
    elif action == "task":
        kind = config.get("task_kind")
        if kind is not None and kind not in AUTOMATION_TASK_KINDS:
            return f"action 'task' needs {{\"task_kind\": {'|'.join(AUTOMATION_TASK_KINDS)}}}"
    elif action == "access_request":
        if not isinstance(config.get("access_profile_id"), int):
            return "action 'access_request' needs {\"access_profile_id\": int}"
    elif action == "mark":
        target = config.get("target")
        if target == "lifecycle_state":
            if config.get("value") not in LIFECYCLE_STATES:
                return f"mark lifecycle_state value must be one of {LIFECYCLE_STATES}"
        elif target == "is_active":
            if not isinstance(config.get("value"), bool):
                return "mark is_active value must be a boolean"
        else:
            return 'action \'mark\' needs {"target": "lifecycle_state"|"is_active", "value": ...}'
    return None


# --------------------------------------------------------------------------------------------
# Condition matching (shared by the engine and the dry-run)
# --------------------------------------------------------------------------------------------


def _event_privileged(event: LifecycleEvent) -> bool:
    """The privileged flag an event carries for the ``privileged`` condition."""
    details = event.details or {}
    if event.event_type in ("access_granted", "access_removed"):
        return bool(details.get("privileged"))
    if event.event_type == "leaver":
        return bool(details.get("held_privileged"))
    return False


async def _identity_account_type(db: AsyncSession, identity: Identity) -> str:
    """The identity's effective ``person``/``service`` (manual flag wins, else name patterns)."""
    from app.services.risk.engine import account_type_for, get_settings

    settings = await get_settings(db)
    accounts = (
        (await db.execute(select(Account).where(Account.identity_id == identity.id)))
        .scalars()
        .all()
    )
    account_names = [
        name
        for name in (account.account_name or account.display_name for account in accounts)
        if name
    ]
    return account_type_for(identity, settings.service_account_patterns or [], account_names)


async def _condition_matches(db: AsyncSession, rule: AutomationRule, event: LifecycleEvent) -> bool:
    """Does the rule's condition match the event? (the exact matcher both paths share)."""
    condition = rule.condition
    value = rule.condition_value or {}
    if condition == "always":
        return True
    if condition == "source":
        return event.source_id == int(value.get("source_id"))
    if condition == "privileged":
        return _event_privileged(event) == bool(value.get("privileged"))
    identity = await db.get(Identity, event.identity_id)
    if identity is None:
        return False
    if condition == "department":
        departments = value.get("departments") or []
        return bool(departments) and identity.department in departments
    if condition == "account_type":
        return await _identity_account_type(db, identity) == value.get("account_type")
    if condition == "lifecycle_state":
        states = value.get("states") or []
        return identity.lifecycle_state in states
    return False


async def rule_for(db: AsyncSession, event: LifecycleEvent) -> AutomationRule | None:
    """The winning enabled rule for an event: explicit condition > ``always``, then lowest id.

    Exactly one winner per event. Both the engine and the dry-run use this matcher.
    """
    rules = (
        (
            await db.execute(
                select(AutomationRule).where(
                    AutomationRule.event_type == event.event_type,
                    AutomationRule.enabled.is_(True),
                )
            )
        )
        .scalars()
        .all()
    )
    best: AutomationRule | None = None
    for rule in rules:
        if not await _condition_matches(db, rule, event):
            continue
        if best is None:
            best = rule
            continue
        if SPECIFICITY[rule.condition] > SPECIFICITY[best.condition] or (
            SPECIFICITY[rule.condition] == SPECIFICITY[best.condition] and rule.id < best.id
        ):
            best = rule
    return best


# --------------------------------------------------------------------------------------------
# Action-description builder (shared: the dry-run preview IS what the engine would do)
# --------------------------------------------------------------------------------------------


async def action_description(db: AsyncSession, rule: AutomationRule, event: LifecycleEvent) -> str:
    """A human-readable sentence describing what ``rule`` would do for ``event``."""
    action = rule.action
    config = rule.action_config or {}
    identity = await db.get(Identity, event.identity_id)
    identity_label = (
        (identity.display_name or identity.username) if identity else f"#{event.identity_id}"
    )

    if action == "notify":
        recipients = await _notify_recipients(db, event, identity, config)
        names = [name for name in _recipient_labels(db, recipients)]
        key = config.get("template_event_key", "lifecycle_event")
        return f"notify {key} → {', '.join(names) or 'nobody'}"
    if action == "task":
        kind = config.get("task_kind") or DEFAULT_TASK_KIND.get(event.event_type, "review")
        entitlement = (
            await db.get(Entitlement, event.entitlement_id) if event.entitlement_id else None
        )
        name = (entitlement.display_name or entitlement.name) if entitlement else "access"
        if kind == "review":
            return f"open task (review) for {identity_label}"
        return f"open task ({kind}) {name} for {identity_label}"
    if action == "access_request":
        from app.models.access_profile import AccessProfile

        profile = await db.get(AccessProfile, config.get("access_profile_id"))
        name = profile.name if profile else f"profile #{config.get('access_profile_id')}"
        return f"create access request {name} for {identity_label}"
    if action == "mark":
        target = config.get("target")
        return f"mark {target} → {config.get('value')} (and notify manager + identity)"
    return f"{action}"


def _recipient_labels(
    db: AsyncSession, recipients: list[tuple[Identity | None, User | None]]
) -> list[str]:
    labels: list[str] = []
    for identity, user in recipients:
        if identity is not None:
            labels.append(identity.display_name or identity.username)
        elif user is not None:
            labels.append(getattr(user, "display_name", None) or user.username or "admin")
        else:
            labels.append("administrator")
    return labels


# --------------------------------------------------------------------------------------------
# Recipient resolution for the ``notify`` action
# --------------------------------------------------------------------------------------------


async def _notify_recipients(
    db: AsyncSession,
    event: LifecycleEvent,
    identity: Identity | None,
    config: dict[str, Any] | None = None,
) -> list[tuple[Identity | None, User | None]]:
    """Resolve the rule's configured recipients (roles/identities), de-duplicated.

    Role vocabulary: ``manager`` / ``source_owner`` / ``technician`` (the remediator) /
    ``reviewer`` (the certification reviewer — the identity's manager in a lifecycle context) /
    ``administrator`` / ``identity`` (the event's person). An unresolvable role falls back to
    the administrators. With no configured ``recipients`` the default is the identity's manager.
    """
    from app.services.routing import load_routing_settings, resolve_route

    settings = await load_routing_settings(db)
    source = await db.get(DataSource, event.source_id) if event.source_id else None
    recipients = (config or {}).get("recipients") or [{"type": "role", "role": "manager"}]
    out: list[tuple[Identity | None, User | None]] = []
    seen_identities: set[int] = set()
    seen_users: set[int] = set()

    async def add_identity(identity_id: int | None) -> None:
        if identity_id is None:
            return
        ident = await db.get(Identity, identity_id)
        if ident is None or ident.id in seen_identities:
            return
        seen_identities.add(ident.id)
        out.append((ident, await _user_for_identity(db, ident.id)))

    async def add_user(user: User | None) -> None:
        if user is None or user.id in seen_users:
            return
        seen_users.add(user.id)
        out.append((None, user))

    async def add_admins() -> None:
        for admin in await _admins(db):
            await add_user(admin)

    for entry in recipients:
        if not isinstance(entry, dict):
            continue
        if entry.get("type") == "identity":
            await add_identity(entry.get("identity_id"))
            continue
        role = entry.get("role")
        if role == "administrator":
            await add_admins()
        elif role == "identity":
            await add_identity(event.identity_id)
        elif role in ("manager", "reviewer"):
            # ``reviewer`` is the certification reviewer; without a campaign it is the manager.
            resolution = await resolve_route(
                db,
                ["manager"],
                identity=identity,
                source=source,
                fallback_to_admins=settings.fallback_to_admins,
                default_technician_identity_id=settings.default_technician_identity_id,
            )
            if resolution.identity_id is not None:
                await add_identity(resolution.identity_id)
            elif resolution.role == "administrator" or resolution.is_admin_fallback:
                await add_admins()
        elif role in ("source_owner", "technician"):
            resolution = await resolve_route(
                db,
                [role],
                identity=identity,
                source=source,
                fallback_to_admins=settings.fallback_to_admins,
                default_technician_identity_id=settings.default_technician_identity_id,
            )
            if resolution.identity_id is not None:
                await add_identity(resolution.identity_id)
            elif resolution.role == "administrator" or resolution.is_admin_fallback:
                await add_admins()
        else:
            # Unknown role → administrator fallback.
            await add_admins()
    return out


async def _user_for_identity(db: AsyncSession, identity_id: int | None) -> User | None:
    if identity_id is None:
        return None
    return await db.scalar(
        select(User).where(User.identity_id == identity_id, User.is_active.is_(True))
    )


async def _admins(db: AsyncSession) -> list[User]:
    return list(
        (await db.execute(select(User).where(User.role == "admin", User.is_active.is_(True))))
        .scalars()
        .all()
    )


# --------------------------------------------------------------------------------------------
# The four actions
# --------------------------------------------------------------------------------------------


async def _lifecycle_context(db: AsyncSession, event: LifecycleEvent) -> dict[str, Any]:
    """The base template context for a lifecycle event's notification."""
    identity = await db.get(Identity, event.identity_id)
    source = await db.get(DataSource, event.source_id) if event.source_id else None
    entitlement = await db.get(Entitlement, event.entitlement_id) if event.entitlement_id else None
    return {
        "app_name": "Simplified-IAM",
        "identity_name": (identity.display_name or identity.username) if identity else "",
        "username": identity.username if identity else "",
        "department": (identity.department or "") if identity else "",
        "source_name": source.name if source else "",
        "entitlement_name": (entitlement.display_name or entitlement.name) if entitlement else "",
        "event_type": event.event_type,
        "pending_count": 1,
        "due_date": "—",
    }


async def _action_notify(
    db: AsyncSession, rule: AutomationRule, event: LifecycleEvent
) -> dict[str, Any]:
    """Send through the K ``notify_event`` path with the rule's template event key."""
    from app.services.policies import action_link, notify_event

    identity = await db.get(Identity, event.identity_id)
    context = await _lifecycle_context(db, event)
    template_event_key = (rule.action_config or {}).get("template_event_key", "lifecycle_event")
    recipients = await _notify_recipients(db, event, identity, rule.action_config or {})
    notification_ids: list[int] = []
    for recipient_identity, recipient_user in recipients:
        results = await notify_event(
            db,
            event_key=template_event_key,
            reference_type="lifecycle_event",
            reference_id=event.id,
            recipient_identity=recipient_identity,
            recipient_user=recipient_user,
            context=context,
            link=action_link("lifecycle_event", event.id),
            track=False,
        )
        for result in results:
            if result.row is not None:
                notification_ids.append(result.row.id)
    return {"notification_ids": notification_ids, "recipients": len(recipients)}


async def _action_task(
    db: AsyncSession, rule: AutomationRule, event: LifecycleEvent
) -> dict[str, Any]:
    """Open a Phase H remediation task (remove/grant/review) for the event.

    ``review`` opens a review task for the event's identity (assignee = reviewer = the identity's
    manager, admin fallback). ``remove`` / ``grant`` name the event's entitlement and route the
    assignee technician → source owner → administrator. The task's own Phase H notification tells
    the assignee, so no separate ``notify`` action is needed.
    """
    from app.services.remediation import RemediationTask, _notify_task
    from app.services.routing import DEFAULT_REVOKE_ROUTE, load_routing_settings, resolve_for_item

    config = rule.action_config or {}
    kind = config.get("task_kind") or DEFAULT_TASK_KIND.get(event.event_type, "review")
    identity = await db.get(Identity, event.identity_id)
    source = await db.get(DataSource, event.source_id) if event.source_id else None
    settings = await load_routing_settings(db)

    if kind == "review":
        # Assignee = the reviewer (the identity's manager; admin fallback).
        resolution = await resolve_for_item(
            db,
            ["manager"],
            identity=identity,
            source=source,
            exclude_identity_id=event.identity_id,
        )
        entitlement_id: int | None = None
        checklist: list[dict[str, Any]] | None = None
    else:
        if event.entitlement_id is None and kind == "grant":
            raise ValueError("task (grant) needs an access event with an entitlement")
        route = settings.default_revoke_route or DEFAULT_REVOKE_ROUTE
        resolution = await resolve_for_item(
            db,
            route,
            identity=identity,
            source=source,
            exclude_identity_id=event.identity_id,
        )
        entitlement_id = event.entitlement_id
        checklist = None
        if kind == "grant" and event.entitlement_id is not None:
            entitlement = await db.get(Entitlement, event.entitlement_id)
            checklist = [
                {
                    "id": event.entitlement_id,
                    "name": entitlement.name if entitlement else "",
                    "display_name": entitlement.display_name if entitlement else "",
                    "entitlement_type": entitlement.entitlement_type if entitlement else "",
                }
            ]

    task = RemediationTask(
        kind=kind,
        identity_id=event.identity_id,
        entitlement_id=entitlement_id,
        entitlements_json=checklist,
        source_id=event.source_id,
        assignee_identity_id=resolution.identity_id,
        route_used=resolution.as_dict(),
        status="open",
        decided_by="system:automation",
        decided_at=utcnow(),
        decided_comment=f"Automation rule #{rule.id} ({rule.name or rule.event_type})",
        verification="pending",
    )
    db.add(task)
    await db.flush()
    await append_audit(
        db,
        actor="system:automation",
        action="remediation.open",
        entity_type="remediation_task",
        entity_id=task.id,
        details={
            "automation_rule_id": rule.id,
            "event_id": event.id,
            "identity_id": event.identity_id,
            "entitlement_id": entitlement_id,
            "kind": kind,
            "route_used": resolution.as_dict(),
            "assignee_identity_id": resolution.identity_id,
        },
    )
    await _notify_task(db, task, campaign=None, actor="system:automation")
    return {"remediation_task_id": task.id, "kind": kind}


async def _action_access_request(
    db: AsyncSession, rule: AutomationRule, event: LifecycleEvent
) -> dict[str, Any]:
    """Submit a Phase H access request for the event's identity (system actor = an admin)."""
    from app.services.requests.submit import create_request

    profile_id = int((rule.action_config or {})["access_profile_id"])
    admin = await db.scalar(
        select(User).where(User.role == "admin", User.is_active.is_(True)).order_by(User.id)
    )
    if admin is None:
        raise ValueError("access_request needs an administrator login")
    request = await create_request(
        db,
        admin,
        access_profile_id=profile_id,
        identity_id=event.identity_id,
        justification=f"Automation rule #{rule.id} ({rule.name or rule.event_type})",
        ip_address=None,
    )
    return {"access_request_id": request.id}


async def _action_mark(
    db: AsyncSession, rule: AutomationRule, event: LifecycleEvent
) -> dict[str, Any]:
    """Set the identity's ``lifecycle_state`` or ``is_active`` — and announce it.

    A lifecycle-state change must never be silent: after applying the change, send the
    ``lifecycle_event`` notification to the identity's manager and the identity.
    """
    from app.services.policies import action_link, notify_event

    config = rule.action_config or {}
    target = config.get("target")
    value = config.get("value")
    identity = await db.get(Identity, event.identity_id)
    if identity is None:
        raise ValueError("mark: identity no longer exists")
    if target == "lifecycle_state":
        identity.lifecycle_state = value
    elif target == "is_active":
        identity.is_active = bool(value)
    else:  # pragma: no cover - validation rejects this
        raise ValueError("mark: unknown target")
    await db.flush()

    context = await _lifecycle_context(db, event)
    notification_ids: list[int] = []
    recipients = await _notify_recipients(
        db,
        event,
        identity,
        {"recipients": [{"type": "role", "role": "manager"}, {"type": "role", "role": "identity"}]},
    )
    for recipient_identity, recipient_user in recipients:
        results = await notify_event(
            db,
            event_key="lifecycle_event",
            reference_type="lifecycle_event",
            reference_id=event.id,
            recipient_identity=recipient_identity,
            recipient_user=recipient_user,
            context=context,
            link=action_link("lifecycle_event", event.id),
            track=False,
        )
        for result in results:
            if result.row is not None:
                notification_ids.append(result.row.id)
    return {
        "identity_updated": True,
        "target": target,
        "value": value,
        "notification_ids": notification_ids,
    }


async def _run_action(
    db: AsyncSession, rule: AutomationRule, event: LifecycleEvent
) -> dict[str, Any]:
    if rule.action == "notify":
        return await _action_notify(db, rule, event)
    if rule.action == "task":
        return await _action_task(db, rule, event)
    if rule.action == "access_request":
        return await _action_access_request(db, rule, event)
    if rule.action == "mark":
        return await _action_mark(db, rule, event)
    raise ValueError(f"unknown action: {rule.action}")


# --------------------------------------------------------------------------------------------
# Evaluation (the live engine)
# --------------------------------------------------------------------------------------------


async def _insert_run(
    db: AsyncSession,
    *,
    event: LifecycleEvent,
    rule: AutomationRule | None,
    action: str,
    status: str,
    result: dict[str, Any],
    error: str | None,
) -> bool:
    """Insert the fire-once ledger row inside a savepoint; a collision is a no-op."""
    row = AutomationRun(
        event_id=event.id,
        rule_id=rule.id if rule is not None else None,
        action=action,
        result=result,
        status=status,
        error=error,
        fired_at=utcnow(),
    )
    try:
        async with db.begin_nested():
            db.add(row)
            await db.flush()
    except IntegrityError:
        return False
    return True


async def evaluate_pending(db: AsyncSession) -> dict[str, int]:
    """Fire each unprocessed event once; one failing action never blocks the sweep.

    Returns ``{scanned, fired, errors, skipped}``. An event with no matching rule is skipped
    (left unprocessed) so a rule added later still fires on it.
    """
    events = (
        (
            await db.execute(
                select(LifecycleEvent)
                .outerjoin(AutomationRun, AutomationRun.event_id == LifecycleEvent.id)
                .where(AutomationRun.id.is_(None))
                .order_by(LifecycleEvent.occurred_at, LifecycleEvent.id)
            )
        )
        .scalars()
        .all()
    )
    counts = {"scanned": len(events), "fired": 0, "errors": 0, "skipped": 0}
    for event in events:
        rule = await rule_for(db, event)
        if rule is None:
            counts["skipped"] += 1
            continue
        try:
            result = await _run_action(db, rule, event)
            await _insert_run(
                db,
                event=event,
                rule=rule,
                action=rule.action,
                status="success",
                result=result,
                error=None,
            )
            counts["fired"] += 1
            await append_audit(
                db,
                actor="system:automation",
                action="automation.rule_fired",
                entity_type="lifecycle_event",
                entity_id=event.id,
                details={
                    "event_id": event.id,
                    "event_type": event.event_type,
                    "rule_id": rule.id,
                    "action": rule.action,
                    "result": result,
                    "identity_id": event.identity_id,
                    "source_id": event.source_id,
                },
            )
        except Exception as exc:  # noqa: BLE001 - one failing action never blocks the sweep
            error = str(exc) or exc.__class__.__name__
            logger.warning("Automation action failed for event %s: %s", event.id, error)
            await _insert_run(
                db,
                event=event,
                rule=rule,
                action=rule.action,
                status="error",
                result={},
                error=error,
            )
            counts["errors"] += 1
            await append_audit(
                db,
                actor="system:automation",
                action="automation.rule_failed",
                entity_type="lifecycle_event",
                entity_id=event.id,
                details={
                    "event_id": event.id,
                    "event_type": event.event_type,
                    "rule_id": rule.id,
                    "action": rule.action,
                    "error": error,
                    "identity_id": event.identity_id,
                    "source_id": event.source_id,
                },
            )
    await db.flush()
    return counts


# --------------------------------------------------------------------------------------------
# Dry-run (read-only, shares the exact matcher + description builder)
# --------------------------------------------------------------------------------------------


async def dry_run(
    db: AsyncSession,
    rule: AutomationRule,
    *,
    event_type: str,
    limit: int = 100,
    from_occurred: Any = None,
    to_occurred: Any = None,
) -> dict[str, Any]:
    """Preview what ``rule`` would do over recent events — no writes, no audit, no side effects.

    The matcher is the exact :func:`rule_for` predicate (the rule's condition over the events of
    its type) and each would-be action is :func:`action_description` — the same sentence the
    engine's audit records.
    """
    # Only events the engine would still consider: left-join the fire-once ledger, keep the
    # unprocessed ones. This makes the preview agree with ``evaluate_pending`` (which skips an
    # already-fired event) and with the UI's "N unprocessed events match" wording.
    query = (
        select(LifecycleEvent)
        .outerjoin(AutomationRun, AutomationRun.event_id == LifecycleEvent.id)
        .where(
            LifecycleEvent.event_type == event_type,
            AutomationRun.id.is_(None),
        )
    )
    if from_occurred is not None:
        query = query.where(LifecycleEvent.occurred_at >= from_occurred)
    if to_occurred is not None:
        query = query.where(LifecycleEvent.occurred_at <= to_occurred)
    events = (
        (
            await db.execute(
                query.order_by(LifecycleEvent.occurred_at, LifecycleEvent.id).limit(limit)
            )
        )
        .scalars()
        .all()
    )
    matches: list[dict[str, Any]] = []
    for event in events:
        if not await _condition_matches(db, rule, event):
            continue
        matches.append(
            {
                "event_id": event.id,
                "event_type": event.event_type,
                "identity_id": event.identity_id,
                "occurred_at": event.occurred_at.isoformat() if event.occurred_at else None,
                "would_fire": await action_description(db, rule, event),
            }
        )
    return {"scanned": len(events), "matches": len(matches), "would_fire": matches}
