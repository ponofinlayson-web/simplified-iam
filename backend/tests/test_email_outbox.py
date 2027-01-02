"""Outbox tests: enqueue with dedupe, CAS claim, backoff, dev sink, resend, pump."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.email import EmailMessage
from app.models.mixins import utcnow
from app.services.email import outbox
from app.services.email.settings_service import ResolvedEmailConfig
from tests.email_smtpd import CAPTURED, SMTPServer


def config(**overrides: Any) -> ResolvedEmailConfig:
    base: dict[str, Any] = dict(
        enabled=True,
        preset="custom",
        host="127.0.0.1",
        port=2525,
        security="none",
        auth="none",
        username=None,
        secret=None,
        oauth2_tenant=None,
        oauth2_client_id=None,
        oauth2_client_secret=None,
        oauth2_scope=None,
        oauth2_token_url=None,
        from_email="simplified-iam@example.com",
        from_name="Simplified-IAM",
        reply_to=None,
        envelope_from=None,
        helo_hostname="sia.test",
        timeout_seconds=5,
        verify_tls=True,
        tls_ca_pem=None,
        headers={},
        dev_sink="none",
        source="db",
        verified_at=None,
        updated_by=None,
        updated_at=None,
    )
    base.update(overrides)
    return ResolvedEmailConfig(**base)


async def test_notify_enqueues_and_dedupes(db: AsyncSession) -> None:
    payload = {
        "campaign_id": 7,
        "campaign_name": "Q1 access review",
        "days_before": 3,
        "pending_count": 4,
        "due_at": utcnow().isoformat(),
    }
    first = await outbox.notify(
        db,
        "reviewer@example.com",
        "campaign_reminder",
        payload,
        reference_type="campaign",
        reference_id=7,
        dedupe_extra="3",
        respect_settings=False,
    )
    await db.commit()
    assert first.row is not None and first.row.status == "pending"
    assert first.row.subject == "Reminder: Q1 access review is due in 3 days"
    body = first.row.body_text
    assert "reviewer@example.com" in body or "Q1 access review" in body
    second = await outbox.notify(
        db,
        "reviewer@example.com",
        "campaign_reminder",
        payload,
        reference_type="campaign",
        reference_id=7,
        dedupe_extra="3",
        respect_settings=False,
    )
    await db.commit()
    assert second.duplicate is True
    rows = (await db.execute(select(EmailMessage))).scalars().all()
    assert len(rows) == 1


async def test_notify_keeps_the_callers_pending_writes_on_a_dedupe_collision(
    db: AsyncSession,
) -> None:
    """A colliding dedupe key must not roll back the caller's transaction."""
    args = dict(
        recipient="reviewer@example.com",
        template_key="campaign_launched",
        context={"campaign_name": "Q1"},
        reference_type="campaign",
        reference_id=1,
        dedupe_extra="2026-01-01T00:00:00",
        respect_settings=False,
    )
    first = await outbox.notify(db, **args)
    assert first.duplicate is False
    await db.commit()

    # The caller's own uncommitted write, unrelated to the colliding mail.
    pending = EmailMessage(
        to=["someone@example.com"],
        template_key="test_message",
        subject="unrelated pending write",
        status="pending",
    )
    db.add(pending)
    await db.flush()

    second = await outbox.notify(db, **args)
    assert second.duplicate is True
    assert second.row is not None and second.row.id == first.row.id
    await db.commit()

    rows = (await db.execute(select(EmailMessage))).scalars().all()
    assert pending in rows
    assert len([row for row in rows if row.dedupe_key == first.row.dedupe_key]) == 1


async def test_notify_does_not_leave_the_session_unusable(db: AsyncSession) -> None:
    """After a collision the caller can keep using the same session and commit."""
    args = dict(
        recipient="reviewer@example.com",
        template_key="campaign_completed",
        context={"campaign_name": "Q1"},
        reference_type="campaign",
        reference_id=4,
        respect_settings=False,
    )
    await outbox.notify(db, **args)
    collision = await outbox.notify(db, **args)
    assert collision.duplicate is True
    db.add(EmailMessage(to=["x@example.com"], template_key="test_message", subject="later"))
    await db.commit()
    assert len((await db.execute(select(EmailMessage))).scalars().all()) == 2


async def test_notify_skips_when_there_is_no_recipient(db: AsyncSession) -> None:
    result = await outbox.notify(
        db,
        "",
        "campaign_reminder",
        {"campaign_name": "X"},
        respect_settings=False,
    )
    await db.commit()
    assert result.skipped
    assert result.row is not None
    assert result.row.skip_reason == "no_recipient_email"
    assert result.row.to == []


async def test_notify_skips_an_invalid_recipient(db: AsyncSession) -> None:
    result = await outbox.notify(db, "not-an-address", "test_message", {}, respect_settings=False)
    await db.commit()
    assert result.skipped
    assert result.row is not None
    assert result.row.skip_reason == "invalid_recipient"


async def test_notify_respects_disabled_email(db: AsyncSession) -> None:
    from app.models.email import EmailSettings

    db.add(EmailSettings(preset="custom", enabled=False))
    await db.flush()
    result = await outbox.notify(db, "reviewer@example.com", "test_message", {})
    await db.commit()
    assert result.skipped
    assert result.row is not None
    assert result.row.skip_reason == "email_disabled"


async def test_claim_is_a_compare_and_set(db: AsyncSession) -> None:
    rows = [
        EmailMessage(
            to=["a@example.com"],
            cc=[],
            subject="s",
            body_text="b",
            template_key="test_message",
            context={},
            status="pending",
            attempts=0,
            next_attempt_at=utcnow(),
        )
        for _ in range(3)
    ]
    db.add_all(rows)
    await db.flush()
    ids = [row.id for row in rows]
    first = await outbox.claim_due(db, limit=2)
    assert sorted(first) == sorted(ids[:2])
    for claimed_id in first:
        claimed = await db.get(EmailMessage, claimed_id)
        assert claimed is not None and claimed.status == "sending"
    second = await outbox.claim_due(db, limit=2)
    assert second == [ids[2]]


async def test_pump_sends_and_backoff_retries(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = SMTPServer().start()
    try:
        await outbox.notify(db, "reviewer@example.com", "test_message", {}, respect_settings=False)
        await db.commit()
        monkeypatch.setattr(
            "app.services.email.settings_service.resolve_config",
            _async(config(host="127.0.0.1", port=server.port)),
        )
        stats = await outbox.pump(db)
        assert stats["sent"] == 1
        row = (await db.execute(select(EmailMessage))).scalar_one()
        assert row.status == "sent"
        assert row.sent_at is not None
        assert row.message_id
        assert len(CAPTURED) == 1
    finally:
        server.stop()


def _async(value: Any) -> Any:
    async def _return(*args: Any, **kwargs: Any) -> Any:  # noqa: ANN401
        return value

    return _return


async def test_pump_retries_with_backoff_then_fails(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    import socket

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        closed_port = int(probe.getsockname()[1])
    await outbox.notify(db, "reviewer@example.com", "test_message", {}, respect_settings=False)
    await db.commit()
    monkeypatch.setattr(
        "app.services.email.settings_service.resolve_config",
        _async(config(port=closed_port, timeout_seconds=1)),
    )
    first = await outbox.pump(db)
    assert first["retried"] == 1
    row = (await db.execute(select(EmailMessage))).scalar_one()
    assert row.status == "pending"
    assert row.attempts == 1
    assert row.next_attempt_at > utcnow()
    assert outbox.backoff_for(1) == timedelta(minutes=1)
    assert outbox.backoff_for(2) == timedelta(minutes=5)
    assert outbox.backoff_for(9) == timedelta(minutes=240)
    # Force each subsequent attempt to be due immediately.
    for expected_attempts in range(2, 7):
        row = await db.get(EmailMessage, row.id)
        assert row is not None
        row.next_attempt_at = utcnow()
        await db.commit()
        stats = await outbox.pump(db)
        assert stats["retried"] == (1 if expected_attempts < 6 else 0)
        if expected_attempts < 6:
            assert stats["failed"] == 0
        else:
            assert stats["failed"] == 1
    row = await db.get(EmailMessage, row.id)
    assert row is not None
    assert row.status == "failed"
    assert row.attempts == 6
    # Windows reports a timeout for a just-released ephemeral port; Linux reports refused.
    assert row.last_error_code in {"refused", "timeout", "connect"}


async def test_pump_dev_sink_marks_skipped(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    await outbox.notify(db, "reviewer@example.com", "test_message", {}, respect_settings=False)
    await db.commit()
    monkeypatch.setattr(
        "app.services.email.settings_service.resolve_config",
        _async(config(dev_sink="outbox_only")),
    )
    stats = await outbox.pump(db)
    assert stats["skipped"] == 1
    row = (await db.execute(select(EmailMessage))).scalar_one()
    assert row.status == "skipped"
    assert row.skip_reason == "dev_sink"


async def test_resend_requeues_a_message(db: AsyncSession) -> None:
    row = EmailMessage(
        to=["a@example.com"],
        cc=[],
        subject="s",
        body_text="b",
        template_key="test_message",
        context={},
        status="failed",
        attempts=6,
        next_attempt_at=utcnow(),
        last_error="boom",
        last_error_code="refused",
        dedupe_key="k",
    )
    db.add(row)
    await db.flush()
    updated = await outbox.resend(db, row.id)
    assert updated is not None
    assert updated.status == "pending"
    assert updated.attempts == 0
    assert updated.dedupe_key is None
    assert updated.last_error is None
    assert await outbox.resend(db, 99999) is None


async def test_pump_lock_prevents_concurrent_runs(db: AsyncSession) -> None:
    import asyncio

    async with outbox._pump_lock:
        stats = await outbox.pump_with_lock(db)
    assert stats["claimed"] == 0
    result = asyncio.create_task(outbox.pump_with_lock(db))
    await asyncio.sleep(0)
    locked = outbox._pump_lock.locked()
    await result
    assert locked is True


async def test_dedupe_key_is_stable_and_bounded() -> None:
    key = outbox._dedupe_key("campaign_reminder", "campaign", "7", "a@example.com", "3")
    assert key == "campaign_reminder:campaign:7:a@example.com:3"
    long_key = outbox._dedupe_key("x" * 300, None, None, None, None)
    assert len(long_key) <= 255


async def test_template_keys_cover_the_brief() -> None:
    from app.services.email.templates import TEMPLATES

    assert set(TEMPLATES) == {
        "campaign_launched",
        "campaign_reminder",
        "campaign_overdue",
        "campaign_completed",
        "campaign_cancelled",
        # Phase H: the policy layer's generic message (subject/intro rendered by the policy).
        "policy_message",
        "test_message",
        # Phase J: a scheduled report's recipients get a link, never an attachment.
        "report_ready",
        # Phase K: one digest listing every open item for a digest-enabled repeating event.
        "digest",
    }
    subject, text, html = TEMPLATES["campaign_reminder"](
        {"campaign_name": "C", "campaign_id": 1, "days_before": 3, "pending_count": 2}
    )
    assert "C" in subject
    assert "3 days" in subject
    assert "<html" in html.lower()
    assert "http" in text  # the text alternative carries the absolute link


async def test_skipped_rows_carry_the_dedupe_key(db: AsyncSession) -> None:
    """Regression (2026-12-25): a key-less skipped row let every sweep re-queue the same mail."""
    args = dict(
        recipient="admin@localhost",  # the bootstrap admin's address: no dot in the domain
        template_key="campaign_cancelled",
        context={"campaign_name": "Q1"},
        reference_type="campaign",
        reference_id=4,
        dedupe_extra="2026-01-01T00:00:00",
        respect_settings=False,
    )
    first = await outbox.notify(db, **args)
    await db.commit()
    assert first.skipped and first.row is not None and first.duplicate is False
    assert first.row.skip_reason == "invalid_recipient"
    assert first.row.dedupe_key is not None
    second = await outbox.notify(db, **args)
    await db.commit()
    assert second.duplicate is True
    assert second.row is not None and second.row.id == first.row.id
    assert len((await db.execute(select(EmailMessage))).scalars().all()) == 1


async def test_skipped_rows_dedupe_while_email_is_disabled(db: AsyncSession) -> None:
    from app.models.email import EmailSettings

    db.add(EmailSettings(preset="custom", enabled=False))
    await db.flush()
    args = dict(recipient="reviewer@example.com", template_key="test_message", context={})
    first = await outbox.notify(db, **args)
    second = await outbox.notify(db, **args)
    await db.commit()
    assert first.skipped and first.row is not None and first.row.skip_reason == "email_disabled"
    assert second.duplicate is True
    assert len((await db.execute(select(EmailMessage))).scalars().all()) == 1


async def test_address_less_recipients_keep_one_skipped_row_each(db: AsyncSession) -> None:
    """Without an address the key uses the recipient's own id, so two users stay two rows."""
    from app.models.user import User

    users = [User(username=f"u{index}", email=None, password_hash="x") for index in range(2)]
    db.add_all(users)
    await db.flush()
    results = [
        await outbox.notify(
            db,
            user,
            "campaign_cancelled",
            {"campaign_name": "Q1"},
            reference_type="campaign",
            reference_id=1,
            dedupe_extra="2026-01-01T00:00:00",
            respect_settings=False,
        )
        for user in users
    ]
    await db.commit()
    assert all(item.skipped and item.row is not None for item in results)
    assert [item.duplicate for item in results] == [False, False]
    assert len((await db.execute(select(EmailMessage))).scalars().all()) == 2
    again = await outbox.notify(
        db,
        users[1],
        "campaign_cancelled",
        {"campaign_name": "Q1"},
        reference_type="campaign",
        reference_id=1,
        dedupe_extra="2026-01-01T00:00:00",
        respect_settings=False,
    )
    assert again.duplicate is True


def test_new_message_id_uses_the_from_domain() -> None:
    from app.services.email.settings_service import new_message_id

    mid = new_message_id("notifications@example.com")
    assert mid.startswith("<") and mid.endswith("@example.com>")
    assert new_message_id("bare-string").endswith("@localhost>")
    assert new_message_id(None).endswith("@localhost>")
