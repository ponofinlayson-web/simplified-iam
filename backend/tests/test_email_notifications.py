"""Notification dispatch: campaign lifecycle mail, dedupe, scheduler scan, settings gate."""

from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password
from app.models.campaign import Campaign, CampaignItem
from app.models.email import EmailMessage, NotificationSettings
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.models.mixins import utcnow
from app.models.source import DataSource
from app.models.user import User
from app.services import notifications


async def seed_reviewer(db: AsyncSession, email: str = "reviewer@example.com") -> Identity:
    identity = Identity(username="rev-1", display_name="Rev Iewer", email=email, is_active=True)
    db.add(identity)
    await db.flush()
    return identity


async def seed_campaign(
    db: AsyncSession,
    reviewer: Identity,
    *,
    status: str = "active",
    due_in_days: int | None = 3,
    decisions: tuple[str, ...] = ("pending", "pending"),
    created_by: str | None = "admin",
) -> Campaign:
    source = DataSource(name=f"src-{uuid4().hex[:8]}", source_type="delimited_file")
    db.add(source)
    await db.flush()
    campaign = Campaign(
        name="Q1 access review",
        status=status,
        reviewer_identity_id=reviewer.id,
        due_at=(utcnow() + timedelta(days=due_in_days)).replace(microsecond=0)
        if due_in_days is not None
        else None,
        created_by=created_by,
    )
    db.add(campaign)
    await db.flush()
    for index, decision in enumerate(decisions):
        item_entitlement = Entitlement(
            source_id=source.id, name=f"admins-{index}", entitlement_type="group"
        )
        db.add(item_entitlement)
        await db.flush()
        db.add(
            CampaignItem(
                campaign_id=campaign.id,
                identity_id=reviewer.id,
                entitlement_id=item_entitlement.id,
                decision=decision,
            )
        )
    await db.flush()
    return campaign


async def seed_admin(
    db: AsyncSession, username: str = "admin", email: str = "admin@example.com"
) -> User:
    user = User(
        username=username,
        email=email,
        password_hash=hash_password("admin-password"),
        role="admin",
        is_active=True,
    )
    db.add(user)
    await db.flush()
    return user


async def rows(db: AsyncSession) -> list[EmailMessage]:
    return list((await db.execute(select(EmailMessage))).scalars().all())


async def test_notify_campaign_launched_addresses_the_reviewer(db: AsyncSession) -> None:
    reviewer = await seed_reviewer(db)
    campaign = await seed_campaign(db, reviewer)
    results = await notifications.notify_campaign_launched(db, campaign)
    await db.commit()
    assert len(results) == 1
    row = results[0].row
    assert row is not None
    assert row.to == ["reviewer@example.com"]
    assert row.template_key == "campaign_launched"
    assert "Q1 access review" in row.subject
    assert row.status == "pending"
    assert row.context["campaign_id"] == campaign.id
    assert row.context["item_count"] == 2
    assert "Rev Iewer" in row.body_text


async def test_notify_campaign_launched_requires_active_status(db: AsyncSession) -> None:
    reviewer = await seed_reviewer(db)
    campaign = await seed_campaign(db, reviewer, status="draft")
    assert await notifications.notify_campaign_launched(db, campaign) == []
    await db.commit()
    assert await rows(db) == []


async def test_notify_campaign_launched_skips_without_a_reviewer(db: AsyncSession) -> None:
    campaign = Campaign(name="No reviewer", status="active", created_by="admin")
    db.add(campaign)
    await db.flush()
    assert await notifications.notify_campaign_launched(db, campaign) == []


async def test_notify_campaign_launched_respects_the_toggle(db: AsyncSession) -> None:
    reviewer = await seed_reviewer(db)
    campaign = await seed_campaign(db, reviewer)
    db.add(NotificationSettings(campaign_launched=False))
    await db.flush()
    assert await notifications.notify_campaign_launched(db, campaign) == []
    await db.commit()
    assert await rows(db) == []


async def test_scan_campaigns_queues_a_reminder_once(db: AsyncSession) -> None:
    reviewer = await seed_reviewer(db)
    await seed_campaign(db, reviewer, due_in_days=3)
    first = await notifications.scan_campaigns(db)
    await db.commit()
    assert first == {"reminder": 1, "overdue": 0, "admin_overdue": 0}
    queued = await rows(db)
    assert len(queued) == 1
    assert queued[0].template_key == "campaign_reminder"
    assert "3 days" in queued[0].subject
    second = await notifications.scan_campaigns(db)
    await db.commit()
    assert second == {"reminder": 0, "overdue": 0, "admin_overdue": 0}
    assert len(await rows(db)) == 1


async def test_scan_campaigns_queues_overdue_and_escalates_to_admins(db: AsyncSession) -> None:
    reviewer = await seed_reviewer(db)
    await seed_campaign(db, reviewer, due_in_days=-2)
    await seed_admin(db)
    stats = await notifications.scan_campaigns(db)
    await db.commit()
    assert stats["overdue"] == 1
    assert stats["admin_overdue"] == 1
    queued = await rows(db)
    assert {row.template_key for row in queued} == {"campaign_overdue"}
    assert {tuple(row.to) for row in queued} == {
        ("reviewer@example.com",),
        ("admin@example.com",),
    }
    assert all(row.status == "pending" for row in queued)


async def test_scan_campaigns_honours_reminder_days_and_overdue_toggles(
    db: AsyncSession,
) -> None:
    reviewer = await seed_reviewer(db)
    # 2 days out: not one of the configured reminder days (5), and overdue mail is off.
    await seed_campaign(db, reviewer, due_in_days=2)
    db.add(NotificationSettings(reminder_days_before=[5], campaign_overdue=False))
    await db.flush()
    stats = await notifications.scan_campaigns(db)
    await db.commit()
    assert stats == {"reminder": 0, "overdue": 0, "admin_overdue": 0}
    assert await rows(db) == []


async def test_notify_campaign_completed_addresses_the_creator(db: AsyncSession) -> None:
    reviewer = await seed_reviewer(db)
    campaign = await seed_campaign(
        db, reviewer, status="completed", decisions=("approved", "revoked")
    )
    await seed_admin(db)
    results = await notifications.notify_campaign_closed(db, campaign, completed=True)
    await db.commit()
    assert len(results) == 1
    row = results[0].row
    assert row is not None
    assert row.to == ["admin@example.com"]
    assert row.template_key == "campaign_completed"
    assert row.context["stats"]["approved"] == 1
    assert row.context["stats"]["revoked"] == 1
    assert row.context["stats"]["completion_percent"] == 100.0


async def test_notify_campaign_cancelled_falls_back_to_admins(db: AsyncSession) -> None:
    reviewer = await seed_reviewer(db)
    campaign = await seed_campaign(db, reviewer, status="cancelled", created_by="ghost-user")
    await seed_admin(db, username="some-admin", email="some-admin@example.com")
    results = await notifications.notify_campaign_closed(db, campaign, completed=False)
    await db.commit()
    assert len(results) == 1
    row = results[0].row
    assert row is not None
    assert row.to == ["some-admin@example.com"]
    assert row.template_key == "campaign_cancelled"


async def test_sweep_completed_campaigns_queues_once_per_campaign(db: AsyncSession) -> None:
    reviewer = await seed_reviewer(db)
    await seed_campaign(db, reviewer, status="completed")
    await seed_admin(db)
    assert await notifications.sweep_completed_campaigns(db) == 1
    await db.commit()
    assert await notifications.sweep_completed_campaigns(db) == 0
    await db.commit()
    queued = await rows(db)
    assert len(queued) == 1
    assert queued[0].template_key == "campaign_completed"


async def test_scan_campaigns_respects_the_completed_toggle(db: AsyncSession) -> None:
    reviewer = await seed_reviewer(db)
    await seed_campaign(db, reviewer, due_in_days=-2)
    await seed_admin(db)
    db.add(NotificationSettings(overdue_escalate_to_admins=False))
    await db.flush()
    stats = await notifications.scan_campaigns(db)
    await db.commit()
    assert stats["overdue"] == 1
    assert stats["admin_overdue"] == 0


async def test_scope_summary_describes_the_scope() -> None:
    assert notifications.scope_summary(None) == "All sources, all entitlement types"
    text = notifications.scope_summary({"source_ids": [1, 2], "entitlement_types": ["role"]})
    assert "2 source(s)" in text
    assert "role" in text


async def test_due_soon_is_true_only_near_the_deadline(db: AsyncSession) -> None:
    reviewer = await seed_reviewer(db)
    near = await seed_campaign(db, reviewer, due_in_days=2)
    assert notifications.due_soon(near, days=7) is True
    far = await seed_campaign(db, reviewer, due_in_days=30)
    assert notifications.due_soon(far, days=7) is False
    no_due = await seed_campaign(db, reviewer, due_in_days=None)
    assert notifications.due_soon(no_due, days=7) is False


async def test_sweep_does_not_regrow_a_skipped_creator_mail(db: AsyncSession) -> None:
    """Regression (2026-12-25): the bootstrap admin's ``admin@localhost`` is not deliverable, and
    the sweep used to insert a fresh skipped row on every 30 s scheduler tick."""
    reviewer = await seed_reviewer(db)
    await seed_campaign(db, reviewer, status="cancelled", created_by="admin")
    await seed_admin(db, username="admin", email="admin@localhost")
    assert await notifications.sweep_completed_campaigns(db) == 1
    await db.commit()
    assert await notifications.sweep_completed_campaigns(db) == 0
    assert await notifications.sweep_completed_campaigns(db) == 0
    await db.commit()
    queued = await rows(db)
    assert len(queued) == 1
    assert queued[0].template_key == "campaign_cancelled"
    assert queued[0].status == "skipped"
    assert queued[0].skip_reason == "invalid_recipient"
