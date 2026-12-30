"""Phase L: lifecycle event derivation + bounded automation rules."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from app.models.account import Account, AccountEntitlement
from app.models.audit import AuditEntry
from app.models.automation import AutomationRule, AutomationRun
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.models.lifecycle import LifecycleEvent
from app.models.notifications import POLICY_DEFAULTS, NotificationPolicy
from app.models.remediation import RemediationTask
from app.models.source import DataSource
from app.models.sync import SyncRun
from app.schemas.automation import AutomationRuleIn
from app.services.automation import (
    action_description,
    dry_run,
    evaluate_pending,
    rule_for,
    seed_default_rules,
    validate_rule_payload,
)
from app.services.lifecycle import capture_state, derive_events

# --------------------------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------------------------


async def _source(db) -> DataSource:
    source = DataSource(
        name="HR feed",
        source_type="delimited_file",
        is_authoritative=True,
        connector_config={},
    )
    db.add(source)
    await db.flush()
    return source


async def _identity(
    db,
    source: DataSource,
    *,
    username: str = "alice",
    lifecycle_state: str = "active",
    is_active: bool = True,
    department: str | None = "Engineering",
) -> Identity:
    identity = Identity(
        username=username,
        display_name=username,
        email=f"{username}@corp.example.com",
        lifecycle_state=lifecycle_state,
        is_active=is_active,
        department=department,
    )
    db.add(identity)
    await db.flush()
    account = Account(
        source_id=source.id,
        identity_id=identity.id,
        native_id=f"{username}-1",
        account_name=username,
        is_active=is_active,
    )
    db.add(account)
    await db.flush()
    return identity


async def _entitlement(
    db, source: DataSource, name: str, *, privileged: bool = False
) -> Entitlement:
    entitlement = Entitlement(source_id=source.id, name=name, is_privileged=privileged)
    db.add(entitlement)
    await db.flush()
    return entitlement


async def _link(db, account_id: int, entitlement_id: int) -> None:
    db.add(AccountEntitlement(account_id=account_id, entitlement_id=entitlement_id))
    await db.flush()


async def _run(db, source: DataSource) -> SyncRun:
    run = SyncRun(source_id=source.id, status="success", trigger="manual")
    db.add(run)
    await db.flush()
    return run


async def _account_id(db, identity_id: int) -> int:
    return int(await db.scalar(select(Account.id).where(Account.identity_id == identity_id)))


# --------------------------------------------------------------------------------------------
# derivation: all five event types + idempotency
# --------------------------------------------------------------------------------------------


async def test_derive_joiner_and_access_granted(db) -> None:
    source = await _source(db)
    run = await _run(db, source)
    before = await capture_state(db, source.id)
    assert before == {}

    identity = await _identity(db, source)
    entitlement = await _entitlement(db, source, "admins", privileged=True)
    await _link(db, await _account_id(db, identity.id), entitlement.id)
    await db.commit()

    counts = await derive_events(db, source, run, before)
    assert counts["joiner"] == 1
    assert counts["access_granted"] == 1
    assert counts["mover"] == counts["leaver"] == counts["access_removed"] == 0

    event = (
        await db.execute(select(LifecycleEvent).where(LifecycleEvent.event_type == "joiner"))
    ).scalar_one()
    assert event.identity_id == identity.id
    assert event.source_id == source.id
    assert event.details == {"created": True, "lifecycle_state": "active"}

    grant = (
        await db.execute(
            select(LifecycleEvent).where(LifecycleEvent.event_type == "access_granted")
        )
    ).scalar_one()
    assert grant.entitlement_id == entitlement.id
    assert grant.details["privileged"] is True


async def test_derive_mover(db) -> None:
    source = await _source(db)
    identity = await _identity(db, source, department="Engineering")
    await db.commit()
    before = await capture_state(db, source.id)

    identity.department = "Sales"
    identity.title = "Lead"
    await db.commit()
    run = await _run(db, source)

    counts = await derive_events(db, source, run, before)
    assert counts["mover"] == 1
    assert (
        counts["joiner"]
        == counts["leaver"]
        == counts["access_granted"]
        == counts["access_removed"]
        == 0
    )

    event = (
        await db.execute(select(LifecycleEvent).where(LifecycleEvent.event_type == "mover"))
    ).scalar_one()
    assert event.details["changed"] == ["department", "title"]
    assert event.details["from"] == {"department": "Engineering", "title": None}
    assert event.details["to"] == {"department": "Sales", "title": "Lead"}


async def test_derive_leaver(db) -> None:
    source = await _source(db)
    identity = await _identity(db, source, lifecycle_state="active", is_active=True)
    entitlement = await _entitlement(db, source, "sudo", privileged=True)
    await _link(db, await _account_id(db, identity.id), entitlement.id)
    await db.commit()
    before = await capture_state(db, source.id)

    identity.lifecycle_state = "terminated"
    identity.is_active = False
    await db.commit()
    run = await _run(db, source)

    counts = await derive_events(db, source, run, before)
    assert counts["leaver"] == 1
    assert counts["joiner"] == counts["mover"] == 0

    event = (
        await db.execute(select(LifecycleEvent).where(LifecycleEvent.event_type == "leaver"))
    ).scalar_one()
    assert event.details["from_lifecycle_state"] == "active"
    assert event.details["to_lifecycle_state"] == "terminated"
    assert event.details["held_privileged"] is True
    assert event.details["entitlement_count"] == 1


async def test_derive_access_removed(db) -> None:
    source = await _source(db)
    identity = await _identity(db, source)
    entitlement = await _entitlement(db, source, "developers")
    account_id = await _account_id(db, identity.id)
    await _link(db, account_id, entitlement.id)
    await db.commit()
    before = await capture_state(db, source.id)
    assert len(before[identity.id]["access"]) == 1

    await db.execute(
        AccountEntitlement.__table__.delete().where(
            AccountEntitlement.account_id == account_id,
            AccountEntitlement.entitlement_id == entitlement.id,
        )
    )
    await db.commit()
    run = await _run(db, source)

    counts = await derive_events(db, source, run, before)
    assert counts["access_removed"] == 1
    event = (
        await db.execute(
            select(LifecycleEvent).where(LifecycleEvent.event_type == "access_removed")
        )
    ).scalar_one()
    assert event.entitlement_id == entitlement.id
    assert event.details["privileged"] is False


async def test_derive_is_idempotent_for_the_same_run(db) -> None:
    source = await _source(db)
    run = await _run(db, source)
    before = await capture_state(db, source.id)
    identity = await _identity(db, source)
    entitlement = await _entitlement(db, source, "admins")
    await _link(db, await _account_id(db, identity.id), entitlement.id)
    await db.commit()

    first = await derive_events(db, source, run, before)
    assert first["joiner"] == 1 and first["access_granted"] == 1

    # A second derivation for the same run/source inserts nothing new (dedupe_key collision).
    second = await derive_events(db, source, run, before)
    assert sum(second.values()) == 0

    total = await db.scalar(select(LifecycleEvent.id).order_by(LifecycleEvent.id.desc()).limit(1))
    assert total is not None
    assert (await db.execute(select(LifecycleEvent))).scalars().all()[0].dedupe_key


async def test_prehire_to_active_is_a_joiner(db) -> None:
    source = await _source(db)
    identity = await _identity(db, source, lifecycle_state="prehire")
    await db.commit()
    before = await capture_state(db, source.id)

    identity.lifecycle_state = "active"
    await db.commit()
    run = await _run(db, source)

    counts = await derive_events(db, source, run, before)
    assert counts["joiner"] == 1


# --------------------------------------------------------------------------------------------
# automation rules: precedence, matching, validation
# --------------------------------------------------------------------------------------------


async def _rule(
    db,
    *,
    event_type: str = "joiner",
    condition: str = "always",
    condition_value: dict[str, Any] | None = None,
    action: str = "notify",
    action_config: dict[str, Any] | None = None,
    enabled: bool = True,
) -> AutomationRule:
    rule = AutomationRule(
        name=f"rule-{event_type}-{condition}",
        event_type=event_type,
        condition=condition,
        condition_value=condition_value,
        action=action,
        action_config=action_config or {},
        enabled=enabled,
    )
    db.add(rule)
    await db.flush()
    return rule


async def test_rule_for_explicit_condition_beats_always(db) -> None:
    source = await _source(db)
    identity = await _identity(db, source, department="Sales")
    await db.commit()
    event = LifecycleEvent(
        identity_id=identity.id,
        event_type="joiner",
        source_id=source.id,
        details={},
        dedupe_key="x",
    )
    db.add(event)
    await db.flush()

    always = await _rule(db, event_type="joiner", condition="always")
    dept = await _rule(
        db,
        event_type="joiner",
        condition="department",
        condition_value={"departments": ["Sales"]},
    )
    await db.commit()

    winner = await rule_for(db, event)
    assert winner is not None and winner.id == dept.id
    assert winner.id != always.id


async def test_rule_for_equal_specificity_lowest_id_wins(db) -> None:
    source = await _source(db)
    identity = await _identity(db, source, department="Sales")
    await db.commit()
    event = LifecycleEvent(
        identity_id=identity.id,
        event_type="joiner",
        source_id=source.id,
        details={},
        dedupe_key="x",
    )
    db.add(event)
    await db.flush()
    first = await _rule(
        db, event_type="joiner", condition="source", condition_value={"source_id": source.id}
    )
    second = await _rule(
        db, event_type="joiner", condition="source", condition_value={"source_id": source.id}
    )
    await db.commit()

    winner = await rule_for(db, event)
    assert winner is not None and winner.id == min(first.id, second.id)


async def test_rule_for_ignores_disabled_and_other_event_types(db) -> None:
    source = await _source(db)
    identity = await _identity(db, source)
    await db.commit()
    event = LifecycleEvent(
        identity_id=identity.id,
        event_type="leaver",
        source_id=source.id,
        details={},
        dedupe_key="x",
    )
    db.add(event)
    await db.flush()
    await _rule(db, event_type="joiner", condition="always")  # wrong event type
    await _rule(db, event_type="leaver", condition="always", enabled=False)  # disabled
    await db.commit()

    assert await rule_for(db, event) is None


async def test_validate_rule_payload_shapes() -> None:
    assert (
        validate_rule_payload(
            event_type="joiner",
            condition="always",
            condition_value=None,
            action="notify",
            action_config={},
        )
        is None
    )
    assert "event_type" in validate_rule_payload(
        event_type="bogus",
        condition="always",
        condition_value=None,
        action="notify",
        action_config={},
    )
    assert "source" in validate_rule_payload(
        event_type="joiner",
        condition="source",
        condition_value={},
        action="notify",
        action_config={},
    )
    assert "access_profile_id" in validate_rule_payload(
        event_type="joiner",
        condition="always",
        condition_value=None,
        action="access_request",
        action_config={},
    )
    assert "mark" in validate_rule_payload(
        event_type="joiner",
        condition="always",
        condition_value=None,
        action="mark",
        action_config={"target": "lifecycle_state", "value": "not-a-state"},
    )
    assert "line break" in validate_rule_payload(
        event_type="joiner",
        condition="always",
        condition_value=None,
        action="notify",
        action_config={"template_event_key": "bad\nkey"},
    )


# --------------------------------------------------------------------------------------------
# evaluate_pending: fire-once + one failure does not block the sweep
# --------------------------------------------------------------------------------------------


async def _event(
    db, source, identity, event_type: str, *, account_id=None, entitlement_id=None
) -> LifecycleEvent:
    event = LifecycleEvent(
        identity_id=identity.id,
        event_type=event_type,
        source_id=source.id,
        account_id=account_id,
        entitlement_id=entitlement_id,
        details={},
        dedupe_key=f"t-{event_type}-{identity.id}",
    )
    db.add(event)
    await db.flush()
    return event


async def test_evaluate_pending_fires_once(db) -> None:
    source = await _source(db)
    identity = await _identity(db, source)
    await db.commit()
    await _event(db, source, identity, "joiner")
    await _rule(
        db,
        event_type="joiner",
        condition="always",
        action="mark",
        action_config={"target": "is_active", "value": False},
    )
    await db.commit()

    first = await evaluate_pending(db)
    assert first["fired"] == 1 and first["scanned"] == 1
    await db.commit()

    # A second sweep sees no unprocessed event.
    second = await evaluate_pending(db)
    assert second["scanned"] == 0 and second["fired"] == 0


async def test_evaluate_pending_failure_does_not_block_sweep(db) -> None:
    source = await _source(db)
    identity = await _identity(db, source)
    await db.commit()
    # The first event's action fails: access_request has no admin to act as.
    bad = await _event(db, source, identity, "joiner")
    good = await _event(db, source, identity, "mover")
    await _rule(
        db,
        event_type="joiner",
        condition="always",
        action="access_request",
        action_config={"access_profile_id": 999},
    )
    await _rule(
        db,
        event_type="mover",
        condition="always",
        action="mark",
        action_config={"target": "is_active", "value": False},
    )
    await db.commit()

    counts = await evaluate_pending(db)
    await db.commit()
    assert counts["fired"] == 1
    assert counts["errors"] == 1
    assert counts["skipped"] == 0

    runs = (await db.execute(select(AutomationRun))).scalars().all()
    by_event = {run.event_id: run for run in runs}
    assert by_event[bad.id].status == "error"
    assert by_event[good.id].status == "success"


async def test_evaluate_pending_no_rule_leaves_event_unprocessed(db) -> None:
    source = await _source(db)
    identity = await _identity(db, source)
    await db.commit()
    await _event(db, source, identity, "joiner")
    await db.commit()

    counts = await evaluate_pending(db)
    assert counts["scanned"] == 1 and counts["skipped"] == 1 and counts["fired"] == 0
    # No run row was written, so the event stays unprocessed.
    assert await db.scalar(select(AutomationRun.id)) is None


# --------------------------------------------------------------------------------------------
# the task action (remove / grant / review)
# --------------------------------------------------------------------------------------------


async def test_task_action_review_opens_review_task(db) -> None:
    source = await _source(db)
    identity = await _identity(db, source)
    await db.commit()
    await _event(db, source, identity, "joiner")
    await _rule(db, event_type="joiner", action="task", action_config={"task_kind": "review"})
    await db.commit()

    counts = await evaluate_pending(db)
    assert counts["fired"] == 1 and counts["errors"] == 0
    await db.commit()

    task = (await db.execute(select(RemediationTask))).scalars().one()
    assert task.kind == "review"
    assert task.identity_id == identity.id
    assert task.entitlement_id is None
    assert task.status == "open"
    # No manager configured → admin fallback (identity_id None, "any administrator").
    assert task.assignee_identity_id is None
    assert task.route_used["is_admin_fallback"] is True


async def test_task_action_remove_for_leaver_has_no_entitlement(db) -> None:
    source = await _source(db)
    identity = await _identity(db, source, lifecycle_state="terminated", is_active=False)
    await db.commit()
    await _event(db, source, identity, "leaver")
    await _rule(db, event_type="leaver", action="task", action_config={"task_kind": "remove"})
    await db.commit()

    counts = await evaluate_pending(db)
    assert counts["fired"] == 1 and counts["errors"] == 0
    await db.commit()

    task = (await db.execute(select(RemediationTask))).scalars().one()
    assert task.kind == "remove"
    assert task.entitlement_id is None


async def test_task_action_grant_names_the_entitlement(db) -> None:
    source = await _source(db)
    identity = await _identity(db, source)
    entitlement = await _entitlement(db, source, "Admin")
    await db.commit()
    await _event(db, source, identity, "access_granted", entitlement_id=entitlement.id)
    await _rule(
        db, event_type="access_granted", action="task", action_config={"task_kind": "grant"}
    )
    await db.commit()

    counts = await evaluate_pending(db)
    assert counts["fired"] == 1 and counts["errors"] == 0
    await db.commit()

    task = (await db.execute(select(RemediationTask))).scalars().one()
    assert task.kind == "grant"
    assert task.entitlement_id == entitlement.id
    assert [item["id"] for item in task.entitlements_json] == [entitlement.id]
    assert task.entitlements_json[0]["name"] == "Admin"


async def test_task_action_grant_without_entitlement_errors(db) -> None:
    source = await _source(db)
    identity = await _identity(db, source)
    await db.commit()
    await _event(db, source, identity, "mover")
    await _rule(db, event_type="mover", action="task", action_config={"task_kind": "grant"})
    await db.commit()

    counts = await evaluate_pending(db)
    assert counts["errors"] == 1 and counts["fired"] == 0
    await db.commit()
    run = (await db.execute(select(AutomationRun))).scalars().one()
    assert run.status == "error"
    assert "entitlement" in run.error


# --------------------------------------------------------------------------------------------
# seed defaults
# --------------------------------------------------------------------------------------------


async def test_seed_default_rules_when_empty(db) -> None:
    assert await seed_default_rules(db) == 3
    await db.commit()
    rules = (await db.execute(select(AutomationRule).order_by(AutomationRule.id))).scalars().all()
    assert [(r.event_type, r.action, r.action_config) for r in rules] == [
        ("joiner", "task", {"task_kind": "review"}),
        ("mover", "task", {"task_kind": "review"}),
        ("leaver", "task", {"task_kind": "remove"}),
    ]
    assert all(r.condition == "always" and r.enabled for r in rules)


async def test_seed_default_rules_does_not_clobber(db) -> None:
    source = await _source(db)
    await _identity(db, source)
    await db.commit()
    await _rule(db, event_type="leaver", action="notify", action_config={})
    await db.commit()

    assert await seed_default_rules(db) == 0
    rules = (await db.execute(select(AutomationRule))).scalars().all()
    assert len(rules) == 1
    assert rules[0].action == "notify"


# --------------------------------------------------------------------------------------------
# dry-run: read-only, shares the matcher + description
# --------------------------------------------------------------------------------------------


async def test_dry_run_performs_no_writes(db) -> None:
    source = await _source(db)
    identity = await _identity(db, source)
    await db.commit()
    await _event(db, source, identity, "joiner")
    await db.commit()

    rule = await _rule(
        db,
        event_type="joiner",
        condition="always",
        action="notify",
        action_config={"template_event_key": "lifecycle_event"},
    )
    await db.commit()

    result = await dry_run(db, rule, event_type="joiner")
    assert result["scanned"] == 1
    assert result["matches"] == 1
    assert result["would_fire"][0]["event_id"] is not None
    assert result["would_fire"][0]["would_fire"].startswith("notify lifecycle_event")

    # Nothing was written: no run row, no notification, no remediation, no audit about a fire.
    assert await db.scalar(select(AutomationRun.id)) is None
    fired = await db.execute(select(AuditEntry).where(AuditEntry.action == "automation.rule_fired"))
    assert fired.scalars().first() is None


async def test_dry_run_description_matches_engine(db) -> None:
    source = await _source(db)
    identity = await _identity(db, source)
    await db.commit()
    event = await _event(db, source, identity, "access_granted", entitlement_id=None)
    await db.commit()

    rule = await _rule(
        db,
        event_type="access_granted",
        condition="always",
        action="mark",
        action_config={"target": "is_active", "value": False},
    )
    await db.commit()

    assert (
        await action_description(db, rule, event)
        == "mark is_active → False (and notify manager + identity)"
    )


# --------------------------------------------------------------------------------------------
# contract pins: policy key + payload key set
# --------------------------------------------------------------------------------------------


def test_lifecycle_event_policy_key_seeded() -> None:
    keys = [row[0] for row in POLICY_DEFAULTS]
    assert "lifecycle_event" in keys


def test_automation_rule_payload_key_set() -> None:
    assert set(AutomationRuleIn.model_fields) == {
        "name",
        "event_type",
        "condition",
        "condition_value",
        "action",
        "action_config",
        "enabled",
    }


async def test_ensure_seeded_creates_lifecycle_policy(db) -> None:
    from app.services.policies import ensure_seeded

    await ensure_seeded(db)
    await db.commit()
    row = await db.scalar(
        select(NotificationPolicy).where(NotificationPolicy.event_key == "lifecycle_event")
    )
    assert row is not None
    assert row.subject == "Identity event: {event_type} for {identity_name}"
