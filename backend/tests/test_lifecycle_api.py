"""Phase L API: lifecycle events RBAC, timeline merge, automation rules + dry-run + evaluate."""

from __future__ import annotations

from httpx import AsyncClient
from sqlalchemy import select

from app.core.security import hash_password
from app.models.account import Account
from app.models.audit import AuditEntry
from app.models.automation import AutomationRule, AutomationRun
from app.models.identity import Identity
from app.models.lifecycle import LifecycleEvent
from app.models.source import DataSource
from app.models.user import User
from app.services.audit_service import append_audit
from tests.conftest import login


async def _seed_identity_event(db, *, username: str = "alice") -> tuple[int, int]:
    """An identity + a joiner lifecycle event, returning (identity_id, event_id)."""
    source = DataSource(
        name="HR", source_type="delimited_file", is_authoritative=True, connector_config={}
    )
    db.add(source)
    await db.flush()
    identity = Identity(
        username=username, display_name=username, email=f"{username}@corp.example.com"
    )
    db.add(identity)
    await db.flush()
    db.add(
        Account(
            source_id=source.id,
            identity_id=identity.id,
            native_id=f"{username}-1",
            account_name=username,
        )
    )
    await db.flush()
    event = LifecycleEvent(
        identity_id=identity.id,
        event_type="joiner",
        source_id=source.id,
        details={"created": True, "lifecycle_state": "active"},
        dedupe_key=f"seed-{username}",
    )
    db.add(event)
    await db.flush()
    await db.commit()
    return identity.id, event.id


async def _seed_user(db, *, username: str, role: str, identity_id: int | None = None) -> None:
    db.add(
        User(
            username=username,
            email=f"{username}@example.com",
            password_hash=hash_password(f"{username}-password"),
            role=role,
            is_active=True,
            identity_id=identity_id,
        )
    )
    await db.commit()


async def test_lifecycle_events_rbac(client: AsyncClient, seeded_db) -> None:
    identity_id, _ = await _seed_identity_event(seeded_db, username="alice")
    await _seed_user(seeded_db, username="reviewer", role="reviewer")

    # A reviewer without a linked identity sees no events.
    await login(client, "reviewer", "reviewer-password")
    scoped = await client.get("/api/lifecycle/events")
    assert scoped.status_code == 200
    assert scoped.json()["total"] == 0

    # Link the reviewer to alice's identity: now they see alice's event only.
    reviewer = await seeded_db.scalar(select(User).where(User.username == "reviewer"))
    reviewer.identity_id = identity_id
    await seeded_db.commit()

    scoped = await client.get("/api/lifecycle/events")
    assert scoped.status_code == 200
    body = scoped.json()
    assert body["total"] == 1
    assert body["items"][0]["identity_id"] == identity_id


async def test_automation_rules_rbac(client: AsyncClient, seeded_db) -> None:
    await _seed_user(seeded_db, username="auditor", role="auditor")
    payload = {
        "name": "notify joiners",
        "event_type": "joiner",
        "condition": "always",
        "condition_value": None,
        "action": "notify",
        "action_config": {"template_event_key": "lifecycle_event"},
        "enabled": True,
    }
    # Auditor can read but not write.
    await login(client, "auditor", "auditor-password")
    assert (await client.get("/api/automation/rules")).status_code == 200
    assert (await client.post("/api/automation/rules", json=payload)).status_code == 403

    # Admin can create; an invalid shape is a 422.
    await login(client)
    created = await client.post("/api/automation/rules", json=payload)
    assert created.status_code == 201
    assert created.json()["event_type"] == "joiner"
    bad = dict(payload, condition="source", condition_value={})
    assert (await client.post("/api/automation/rules", json=bad)).status_code == 422


async def test_automation_rule_contract_key_set(client: AsyncClient) -> None:
    await login(client)
    payload = {
        "event_type": "leaver",
        "condition": "always",
        "condition_value": None,
        "action": "mark",
        "action_config": {"target": "is_active", "value": False},
        "enabled": True,
    }
    created = await client.post("/api/automation/rules", json=payload)
    assert created.status_code == 201
    assert set(created.json()) == {
        "id",
        "name",
        "event_type",
        "condition",
        "condition_value",
        "action",
        "action_config",
        "enabled",
    }


async def test_identity_timeline_merges_events_and_audit(client: AsyncClient, seeded_db) -> None:
    identity_id, _ = await _seed_identity_event(seeded_db, username="bob")
    await append_audit(
        seeded_db,
        actor="admin",
        action="identity.update",
        entity_type="identity",
        entity_id=identity_id,
        details={"department": "Sales"},
    )
    await seeded_db.commit()

    await login(client)
    response = await client.get(f"/api/identities/{identity_id}/timeline")
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"items", "total"}
    assert body["total"] == 2

    kinds = {item["kind"] for item in body["items"]}
    assert kinds == {"lifecycle_event", "audit"}
    lifecycle_item = next(item for item in body["items"] if item["kind"] == "lifecycle_event")
    audit_item = next(item for item in body["items"] if item["kind"] == "audit")
    assert lifecycle_item["event_type"] == "joiner"
    assert audit_item["action"] == "identity.update"


async def test_dry_run_endpoint_no_writes(client: AsyncClient, seeded_db) -> None:
    await _seed_identity_event(seeded_db, username="carol")
    await login(client)

    draft = {
        "event_type": "joiner",
        "condition": "always",
        "condition_value": None,
        "action": "notify",
        "action_config": {"template_event_key": "lifecycle_event"},
    }
    response = await client.post("/api/automation/rules/dry-run", json=draft)
    assert response.status_code == 200
    body = response.json()
    assert body["matches"] == 1
    assert body["would_fire"][0]["would_fire"].startswith("notify lifecycle_event")

    # No run rows or rules were written.
    assert await seeded_db.scalar(select(AutomationRule.id)) is None
    assert await seeded_db.scalar(select(AutomationRun.id)) is None


async def test_evaluate_endpoint_fires_once(client: AsyncClient, seeded_db) -> None:
    await _seed_identity_event(seeded_db, username="dave")
    seeded_db.add(
        AutomationRule(
            name="mark leavers",
            event_type="joiner",
            condition="always",
            condition_value=None,
            action="mark",
            action_config={"target": "is_active", "value": False},
            enabled=True,
        )
    )
    await seeded_db.commit()

    await login(client)
    first = await client.post("/api/automation/evaluate")
    assert first.status_code == 200
    assert first.json()["fired"] == 1

    second = await client.post("/api/automation/evaluate")
    assert second.status_code == 200
    assert second.json()["fired"] == 0
    assert second.json()["scanned"] == 0


async def test_automation_rule_clone(client: AsyncClient, seeded_db) -> None:
    source = DataSource(
        name="Clone HR", source_type="delimited_file", is_authoritative=True, connector_config={}
    )
    seeded_db.add(source)
    await seeded_db.flush()
    seeded_db.add(
        AutomationRule(
            name="leaver cleanup",
            event_type="leaver",
            condition="always",
            condition_value=None,
            action="task",
            action_config={"task_kind": "remove"},
            enabled=True,
        )
    )
    await seeded_db.commit()
    rule_id = await seeded_db.scalar(
        select(AutomationRule.id).where(AutomationRule.name == "leaver cleanup")
    )

    # Auditor can read but not clone.
    await _seed_user(seeded_db, username="auditor2", role="auditor")
    await login(client, "auditor2", "auditor2-password")
    assert (await client.post(f"/api/automation/rules/{rule_id}/clone")).status_code == 403

    await login(client)
    cloned = await client.post(f"/api/automation/rules/{rule_id}/clone")
    assert cloned.status_code == 201, cloned.text
    body = cloned.json()
    assert body["name"] == "leaver cleanup (copy)"
    assert body["event_type"] == "leaver"
    assert body["condition"] == "always"
    assert body["action"] == "task"
    assert body["action_config"] == {"task_kind": "remove"}
    assert body["enabled"] is False

    # The source rule is untouched.
    source_rule = await seeded_db.get(AutomationRule, rule_id)
    assert source_rule.enabled is True
    assert source_rule.name == "leaver cleanup"

    # A second clone gets a distinct name.
    again = await client.post(f"/api/automation/rules/{rule_id}/clone")
    assert again.status_code == 201
    assert again.json()["name"] == "leaver cleanup (copy 2)"

    # The clone is audited.
    audit = await seeded_db.scalar(
        select(AuditEntry).where(AuditEntry.action == "automation.rule_clone")
    )
    assert audit is not None
    assert audit.details["source_rule_id"] == rule_id
    assert audit.details["cloned_rule_id"] == body["id"]
