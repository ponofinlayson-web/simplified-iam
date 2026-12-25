"""``{recipient_name}`` is rendered per recipient, never taken from the event context.

Before 0.8.1 the self-approval-override scan put ``recipient_name: ""`` in the context and
every other caller put the *assignee's* name there, so administrators on the fallback path
were greeted with the assignee's name and the override mail said ``Hello ,``.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from app.models.campaign import Campaign
from app.models.email import EmailMessage
from app.models.identity import Identity
from app.models.notifications import Notification, NotificationPolicy, ReminderState
from app.models.routing import SelfApprovalOverride
from app.models.user import User
from app.services.policies import _apply_policy, notify_event, recipient_name
from tests.conftest import login as _login

pytestmark = pytest.mark.asyncio

EVENT = "remediation_open"


async def _seed(db) -> tuple[NotificationPolicy, Campaign, dict[str, int]]:  # noqa: ANN001
    policy = NotificationPolicy(
        event_key=EVENT,
        enabled=True,
        repeat_every=1,
        repeat_unit="days",
        subject="Open: {item_name}",
        intro_text="Hello {recipient_name}, {item_name} is open.",
    )
    db.add(policy)
    campaign = Campaign(name="Q4 access review", status="active", scope={})
    db.add(campaign)
    await db.flush()
    return policy, campaign, {"sent": 0, "escalations": 0}


async def _messages(db) -> list[EmailMessage]:  # noqa: ANN001
    return list((await db.execute(select(EmailMessage).order_by(EmailMessage.id))).scalars())


async def _in_app_rows(db) -> list[Notification]:  # noqa: ANN001
    return list((await db.execute(select(Notification).order_by(Notification.id))).scalars())


async def test_recipient_name_prefers_display_name_then_username_then_email() -> None:
    assert recipient_name(Identity(display_name="Jane Doe", username="jdoe"), None) == "Jane Doe"
    assert recipient_name(Identity(display_name="  ", username="jdoe"), None) == "jdoe"
    assert (
        recipient_name(Identity(display_name=None, username="", email="j@corp.example.com"), None)
        == "j@corp.example.com"
    )
    user = User(username="admin", email="admin@corp.example.com", password_hash="x")
    assert recipient_name(None, user) == "admin"
    assert recipient_name(None, None) == ""


async def test_context_cannot_override_the_recipient_s_own_name(db) -> None:  # noqa: ANN001
    policy, campaign, counter = await _seed(db)
    jane = Identity(username="jdoe", display_name="Jane Doe", email="jdoe@corp.example.com")
    db.add(jane)
    await db.flush()
    await _apply_policy(
        db,
        event_key=EVENT,
        reference_type="campaign",
        reference_id=campaign.id,
        recipients=[(jane, None)],
        # The event's context describes the task's subject, not who is greeted.
        context={"item_name": "Remove admins", "recipient_name": "Bob (assignee)"},
        link="/campaigns/1",
        policy=policy,
        now=datetime(2026, 1, 1, tzinfo=UTC),
        counter=counter,
    )
    await db.commit()
    message = (await _messages(db))[0]
    assert message.subject == "Open: Remove admins"
    assert "Hello Jane Doe, Remove admins is open." in message.body_text
    assert message.context["recipient_name"] == "Jane Doe"


async def test_admin_escalation_greets_the_admin_not_the_assignee(db) -> None:  # noqa: ANN001
    policy, campaign, counter = await _seed(db)
    policy.escalate_after_repeats = 1
    admin = User(username="admin", email="admin@corp.example.com", password_hash="x", role="admin")
    db.add(admin)
    await db.flush()
    await _apply_policy(
        db,
        event_key=EVENT,
        reference_type="campaign",
        reference_id=campaign.id,
        recipients=[],
        context={"item_name": "Remove admins", "recipient_name": "Bob (assignee)"},
        link="/campaigns/1",
        policy=policy,
        now=datetime(2026, 1, 1, tzinfo=UTC),
        escalation_recipients=[admin],
        counter=counter,
    )
    await db.commit()
    message = (await _messages(db))[0]
    assert "Hello admin, Remove admins is open." in message.body_text
    assert message.context["recipient_name"] == "admin"
    # The in-app row greets the same person.
    notification = (await _in_app_rows(db))[0]
    assert notification.body == "Hello admin, Remove admins is open."
    # The admin has a reminder state like any other recipient.
    states = (await db.execute(select(ReminderState))).scalars().all()
    assert [row.recipient_user_id for row in states] == [admin.id]


async def test_no_known_name_greets_neutrally(db) -> None:  # noqa: ANN001
    policy, campaign, counter = await _seed(db)
    ghost = Identity(username="", display_name=None, email="ghost@corp.example.com")
    db.add(ghost)
    await db.flush()
    await _apply_policy(
        db,
        event_key=EVENT,
        reference_type="campaign",
        reference_id=campaign.id,
        recipients=[(ghost, None)],
        context={"item_name": "Remove admins"},
        link="/campaigns/1",
        policy=policy,
        now=datetime(2026, 1, 1, tzinfo=UTC),
        counter=counter,
    )
    await db.commit()
    message = (await _messages(db))[0]
    assert "Hello ghost@corp.example.com, Remove admins is open." in message.body_text
    # With no address either, the fallback is neutral rather than an empty greeting.
    ghost.email = None
    await _apply_policy(
        db,
        event_key=EVENT,
        reference_type="campaign",
        reference_id=campaign.id,
        recipients=[(ghost, None)],
        context={"item_name": "Remove admins"},
        link="/campaigns/1",
        policy=policy,
        now=datetime(2026, 1, 1, tzinfo=UTC),
        counter=counter,
    )
    await db.commit()
    assert (await _messages(db))[-1].context["recipient_name"] == "there"


async def test_override_scan_greets_each_admin_by_name(db, client, session_maker) -> None:  # noqa: ANN001
    """End to end: the self-approval-override scan addresses each administrator by name."""
    await _login(client)
    bob = Identity(username="bob", display_name="Bob Builder", email="bob@corp.example.com")
    db.add(bob)
    await db.flush()
    db.add(
        SelfApprovalOverride(
            reference_type="campaign_item",
            reference_id=1,
            requested_for_identity_id=bob.id,
            reason="Need to approve my own access",
            requested_by="bob",
        )
    )
    await db.commit()

    response = await client.post("/api/notifications/scan")
    assert response.status_code == 200, response.text
    async with session_maker() as session:
        rows = (await session.execute(select(EmailMessage))).scalars().all()
        in_app = (await session.execute(select(Notification))).scalars().all()
    override_mails = [row for row in rows if row.template_key == "policy_message"]
    assert override_mails, response.text
    assert all("Hello admin," in row.body_text for row in override_mails), [
        row.body_text for row in override_mails
    ]
    assert all("Hello ," not in row.body_text for row in rows)
    assert all(not row.body.startswith("Hello ,") for row in in_app)


async def test_override_scan_without_overrides_queues_nothing(client) -> None:  # noqa: ANN001
    await _login(client)
    response = await client.post("/api/notifications/scan")
    assert response.status_code == 200, response.text
    assert response.json()["overrides"] == 0


async def test_first_occurrence_greets_the_recipient_by_name(db) -> None:  # noqa: ANN001
    """``notify_event`` (task opened, reassignment, sync outcome) renders like ``_deliver``.

    Found on the host after 0.8.1: the reminder path greeted by name, the first occurrence
    still rendered the event context's empty ``recipient_name`` ("Hello ,").
    """
    await _seed(db)
    frank = Identity(username="frank", display_name="Frank Tech", email="frank@corp.example.com")
    db.add(frank)
    await db.flush()
    db.add(
        User(
            username="frank",
            email="frank@corp.example.com",
            password_hash="x",
            identity_id=frank.id,
        )
    )
    await db.commit()
    await notify_event(
        db,
        event_key=EVENT,
        reference_type="remediation_task",
        reference_id=1,
        recipient_identity=frank,
        # The caller's context describes the task's subject - never who is greeted.
        context={"item_name": "Remove admins", "recipient_name": ""},
        link="/remediation/1",
        track=False,
    )
    await db.commit()
    notification = (await _in_app_rows(db))[0]
    assert notification.body.startswith("Hello Frank Tech,"), notification.body
    message = (await _messages(db))[0]
    assert "Hello Frank Tech," in message.body_text
    assert "Hello ," not in message.body_text
