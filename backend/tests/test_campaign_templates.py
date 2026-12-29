"""Campaign templates: manager grouping, idempotent runs, and due-date actions (Phase J)."""

from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account
from app.models.audit import AuditEntry
from app.models.campaign import Campaign, CampaignItem
from app.models.campaign_template import CampaignTemplate, CampaignTemplateRun
from app.models.email import NotificationSettings
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.models.mixins import utcnow
from app.models.source import DataSource
from app.services import campaign_templates as templates
from app.services.email import notifications


async def _seed_identity(
    db: AsyncSession,
    username: str,
    *,
    manager: Identity | None = None,
) -> Identity:
    identity = Identity(
        username=username,
        display_name=username.title().replace("-", " "),
        email=f"{username}@example.com",
        is_active=True,
        manager_identity_id=manager.id if manager else None,
    )
    db.add(identity)
    await db.flush()
    return identity


async def _seed_source(db: AsyncSession) -> DataSource:
    source = DataSource(name=f"src-{uuid4().hex[:8]}", source_type="delimited_file")
    db.add(source)
    await db.flush()
    return source


async def _seed_entitlement(db: AsyncSession, source: DataSource, name: str) -> Entitlement:
    entitlement = Entitlement(source_id=source.id, name=name, entitlement_type="group")
    db.add(entitlement)
    await db.flush()
    return entitlement


async def _link_account(
    db: AsyncSession, source: DataSource, identity: Identity, entitlement: Entitlement
) -> None:
    account = Account(
        source_id=source.id,
        native_id=f"{identity.username}-acct",
        identity_id=identity.id,
        is_orphan=False,
    )
    account.entitlements = [entitlement]
    db.add(account)
    await db.flush()


async def _template(
    db: AsyncSession,
    source: DataSource,
    *,
    reviewer_mode: str = "fixed",
    reviewer: Identity | None = None,
    fallback: Identity | None = None,
    on_due: str = "none",
    recurrence: str = "none",
) -> CampaignTemplate:
    template = CampaignTemplate(
        name=f"tpl-{uuid4().hex[:8]}",
        scope={"source_ids": [source.id], "entitlement_types": ["group"]},
        reviewer_mode=reviewer_mode,
        reviewer_identity_id=reviewer.id if reviewer else None,
        fallback_reviewer_identity_id=fallback.id if fallback else None,
        due_in_days=14,
        on_due=on_due,
        recurrence=recurrence,
    )
    db.add(template)
    await db.flush()
    return template


async def test_manager_grouping_creates_one_campaign_per_manager_plus_fallback(
    db: AsyncSession,
) -> None:
    manager = await _seed_identity(db, "manager")
    alice = await _seed_identity(db, "alice", manager=manager)
    bob = await _seed_identity(db, "bob", manager=manager)
    orphan = await _seed_identity(db, "orphan")
    source = await _seed_source(db)
    entitlement = await _seed_entitlement(db, source, "developers")
    for identity in (alice, bob, orphan):
        await _link_account(db, source, identity, entitlement)
    template = await _template(db, source, reviewer_mode="manager", fallback=manager)
    await db.commit()

    run = await templates.run_template(db, template, now=utcnow())
    await db.commit()

    assert run.status == "completed"
    assert len(run.summary["campaigns"]) == 2  # manager's team + orphan fallback
    assert run.summary["skipped_identities"] == []
    campaigns = (
        (await db.execute(select(Campaign).where(Campaign.template_id == template.id)))
        .scalars()
        .all()
    )
    assert len(campaigns) == 2
    reviewers = {c.reviewer_identity_id for c in campaigns}
    assert reviewers == {manager.id}
    for campaign in campaigns:
        identity_ids = set(campaign.scope["identity_ids"])
        if orphan.id in identity_ids:
            assert identity_ids == {orphan.id}
        else:
            assert identity_ids == {alice.id, bob.id}


async def test_manager_grouping_skips_orphans_without_a_fallback(db: AsyncSession) -> None:
    manager = await _seed_identity(db, "manager")
    alice = await _seed_identity(db, "alice", manager=manager)
    orphan = await _seed_identity(db, "orphan")
    source = await _seed_source(db)
    entitlement = await _seed_entitlement(db, source, "developers")
    for identity in (alice, orphan):
        await _link_account(db, source, identity, entitlement)
    template = await _template(db, source, reviewer_mode="manager")
    await db.commit()

    run = await templates.run_template(db, template, now=utcnow())
    await db.commit()

    assert len(run.summary["campaigns"]) == 1
    assert run.summary["skipped_identities"] == [orphan.id]


async def test_run_template_is_idempotent_per_scheduled_for(db: AsyncSession) -> None:
    reviewer = await _seed_identity(db, "reviewer")
    source = await _seed_source(db)
    entitlement = await _seed_entitlement(db, source, "developers")
    await _link_account(db, source, reviewer, entitlement)
    template = await _template(db, source, reviewer=reviewer)
    await db.commit()

    moment = utcnow()
    first = await templates.run_template(db, template, now=moment, scheduled_for=moment)
    await db.commit()
    second = await templates.run_template(db, template, now=moment, scheduled_for=moment)
    await db.commit()

    assert first.id == second.id  # the same run row is returned
    runs = (
        (
            await db.execute(
                select(CampaignTemplateRun).where(CampaignTemplateRun.template_id == template.id)
            )
        )
        .scalars()
        .all()
    )
    assert len(runs) == 1
    campaigns = (
        (await db.execute(select(Campaign).where(Campaign.template_id == template.id)))
        .scalars()
        .all()
    )
    assert len(campaigns) == 1  # no duplicate campaigns


async def test_due_date_auto_approve_decides_pending_once(db: AsyncSession) -> None:
    reviewer = await _seed_identity(db, "reviewer")
    source = await _seed_source(db)
    entitlement = await _seed_entitlement(db, source, "admins")
    await _link_account(db, source, reviewer, entitlement)
    template = await _template(db, source, reviewer=reviewer, on_due="auto_approve")
    campaign = Campaign(
        name="Auto campaign",
        status="active",
        reviewer_identity_id=reviewer.id,
        due_at=utcnow() - timedelta(days=1),
        created_by="admin",
        template_id=template.id,
        scope={"source_ids": [source.id], "entitlement_types": ["group"]},
    )
    db.add(campaign)
    await db.flush()
    db.add(
        CampaignItem(
            campaign_id=campaign.id,
            identity_id=reviewer.id,
            entitlement_id=entitlement.id,
            decision="pending",
        )
    )
    await db.commit()

    stats = await notifications.scan_campaigns(db)
    await db.commit()

    assert stats == {"reminder": 0, "overdue": 0, "admin_overdue": 0}
    await db.refresh(campaign)
    assert campaign.status == "completed"
    item = (
        (await db.execute(select(CampaignItem).where(CampaignItem.campaign_id == campaign.id)))
        .scalars()
        .first()
    )
    assert item.decision == "approved"
    assert item.decided_by == "system:auto-approve"
    audit = (
        (await db.execute(select(AuditEntry).where(AuditEntry.action == "campaign.auto_approve")))
        .scalars()
        .first()
    )
    assert audit is not None
    assert audit.entity_id == str(campaign.id)

    # A second scan is a no-op: the campaign left the active set.
    second = await notifications.scan_campaigns(db)
    assert second == {"reminder": 0, "overdue": 0, "admin_overdue": 0}


async def test_due_date_escalate_overrides_the_global_toggle(db: AsyncSession) -> None:
    from app.core.security import hash_password

    reviewer = await _seed_identity(db, "reviewer")
    source = await _seed_source(db)
    entitlement = await _seed_entitlement(db, source, "developers")
    await _link_account(db, source, reviewer, entitlement)
    template = await _template(db, source, reviewer=reviewer, on_due="escalate")
    campaign = Campaign(
        name="Escalate campaign",
        status="active",
        reviewer_identity_id=reviewer.id,
        due_at=utcnow() - timedelta(days=1),
        created_by="admin",
        template_id=template.id,
    )
    db.add(campaign)
    # The global escalation toggle is OFF; on_due=escalate must still reach admins.
    db.add(NotificationSettings(campaign_overdue=True, overdue_escalate_to_admins=False))
    admin = Identity(username="admin-id", display_name="Admin", email="admin@example.com")
    db.add(admin)
    await db.flush()
    from app.models.user import User

    db.add(
        User(
            username="admin",
            email="admin@example.com",
            password_hash=hash_password("admin-password"),
            role="admin",
            is_active=True,
            identity_id=admin.id,
        )
    )
    await db.commit()

    stats = await notifications.scan_campaigns(db)
    await db.commit()
    assert stats["admin_overdue"] == 1


TEMPLATE_OUT_KEYS = {
    "id",
    "name",
    "description",
    "scope",
    "reviewer_mode",
    "reviewer_identity_id",
    "reviewer_name",
    "fallback_reviewer_identity_id",
    "fallback_reviewer_name",
    "due_in_days",
    "reminder_days_before",
    "on_due",
    "recurrence",
    "recurrence_day",
    "start_enabled",
    "is_active",
    "next_run_at",
    "last_run_at",
    "created_by",
    "created_at",
    "updated_at",
}


async def test_template_contract(admin_client) -> None:
    payload = {
        "name": "Quarterly manager review",
        "reviewer_mode": "manager",
        "recurrence": "quarterly",
        "recurrence_day": 15,
        "due_in_days": 30,
    }
    response = await admin_client.post("/api/campaign-templates", json=payload)
    assert response.status_code == 201, response.text
    template = response.json()
    assert set(template) == TEMPLATE_OUT_KEYS
    assert template["recurrence"] == "quarterly"
    assert template["next_run_at"] is not None  # computed from the recurrence
    listing = await admin_client.get("/api/campaign-templates")
    assert set(listing.json()) == {"items", "total"}


async def test_template_rbac_auditor_read_only(auditor_client) -> None:
    payload = {
        "name": "Quarterly manager review",
        "reviewer_mode": "manager",
        "recurrence": "quarterly",
        "recurrence_day": 15,
        "due_in_days": 30,
    }
    listing = await auditor_client.get("/api/campaign-templates")
    assert listing.status_code == 200
    assert (await auditor_client.post("/api/campaign-templates", json=payload)).status_code == 403
    assert (
        await auditor_client.put("/api/campaign-templates/999999", json=payload)
    ).status_code == 403
    assert (await auditor_client.delete("/api/campaign-templates/999999")).status_code == 403
    assert (await auditor_client.post("/api/campaign-templates/999999/run")).status_code == 403
