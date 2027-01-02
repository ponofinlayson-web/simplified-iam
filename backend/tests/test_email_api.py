"""Email API: RBAC, secrets write-only, presets, settings validation, delivery log, pump."""

from __future__ import annotations

from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import app.services.email.settings_service as settings_service
from app.models.email import EmailMessage, EmailSettings
from app.models.mixins import utcnow
from app.schemas.email import EmailSettingsOut
from app.services.email.settings_service import ResolvedEmailConfig, settings_out
from tests.email_smtpd import CAPTURED, SMTPServer

SETTINGS_KEYS = {
    "enabled",
    "preset",
    "host",
    "port",
    "security",
    "auth",
    "username",
    "has_secret",
    "oauth2_tenant",
    "oauth2_client_id",
    "has_oauth2_client_secret",
    "oauth2_scope",
    "oauth2_token_url",
    "from_email",
    "from_name",
    "reply_to",
    "envelope_from",
    "helo_hostname",
    "timeout_seconds",
    "verify_tls",
    "has_tls_ca",
    "headers",
    "dev_sink",
    "source",
    "verified_at",
    "updated_by",
    "updated_at",
    "status",
    "can_edit",
}

MESSAGE_KEYS = {
    "id",
    "to",
    "cc",
    "subject",
    "template_key",
    "reference_type",
    "reference_id",
    "status",
    "skip_reason",
    "attempts",
    "last_error_code",
    "last_error",
    "sent_at",
    "message_id",
    "created_at",
    "last_attempt_at",
}


def _async(value: Any) -> Any:
    async def _return(*args: Any, **kwargs: Any) -> Any:  # noqa: ANN401
        return value

    return _return


async def test_read_settings_requires_authentication(client: AsyncClient) -> None:
    response = await client.get("/api/email/settings")
    assert response.status_code == 401


@pytest.mark.parametrize(
    "method,path,payload",
    [
        ("put", "/api/email/settings", {"enabled": False}),
        ("post", "/api/email/test-connection", {}),
        ("post", "/api/email/test-message", {"to": "reviewer@example.com"}),
        ("post", "/api/email/messages/1/resend", None),
        ("post", "/api/email/pump", None),
        ("put", "/api/email/notification-settings", {}),
    ],
)
async def test_writes_are_admin_only(
    reviewer_client: AsyncClient, method: str, path: str, payload: dict | None
) -> None:
    response = await getattr(reviewer_client, method)(path, json=payload)
    assert response.status_code == 403, response.text


@pytest.mark.parametrize(
    "path", ["/api/email/settings", "/api/email/presets", "/api/email/messages"]
)
async def test_reads_are_allowed_for_admin_and_auditor(
    admin_client: AsyncClient, auditor_client: AsyncClient, path: str
) -> None:
    """Readers are admin + auditor (the documented RBAC); a reviewer is refused."""
    for ac in (admin_client, auditor_client):
        response = await ac.get(path)
        assert response.status_code == 200, response.text
    forbidden = await auditor_client.get("/api/email/settings")
    assert forbidden.status_code == 200


async def test_reads_are_refused_for_reviewers(reviewer_client: AsyncClient) -> None:
    for path in ("/api/email/settings", "/api/email/presets", "/api/email/messages"):
        response = await reviewer_client.get(path)
        assert response.status_code == 403, path


async def test_settings_shape_and_secret_masking(admin_client: AsyncClient) -> None:
    response = await admin_client.put(
        "/api/email/settings",
        json={
            "enabled": True,
            "host": "127.0.0.1",
            "port": 2525,
            "security": "none",
            "auth": "password",
            "username": "mailer",
            "secret": "app-password",
            "from_email": "sia@example.com",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == SETTINGS_KEYS
    assert body["has_secret"] is True
    assert "secret" not in body and "app-password" not in response.text
    read = await admin_client.get("/api/email/settings")
    assert read.status_code == 200
    assert set(read.json()) == SETTINGS_KEYS
    assert "app-password" not in read.text


async def test_env_mode_reports_the_full_settings_shape(admin_client: AsyncClient) -> None:
    """A transient env row must serialise exactly like a persisted one (no None ints)."""
    config = ResolvedEmailConfig(
        enabled=True,
        preset="custom",
        host="smtp.example.com",
        port=1025,
        security="none",
        auth="none",
        username=None,
        secret=None,
        oauth2_tenant=None,
        oauth2_client_id=None,
        oauth2_client_secret=None,
        oauth2_scope=None,
        oauth2_token_url=None,
        from_email="sia@example.com",
        from_name=None,
        reply_to=None,
        envelope_from=None,
        helo_hostname=None,
        timeout_seconds=15,
        verify_tls=True,
        tls_ca_pem=None,
        headers={},
        dev_sink="none",
        source="env",
        verified_at=None,
        updated_by=None,
        updated_at=None,
    )
    out = settings_out(config)
    response = EmailSettingsOut.model_validate(out, from_attributes=True)
    assert response.timeout_seconds == 15
    assert set(response.model_dump()) == SETTINGS_KEYS


async def test_settings_persist_and_audit(admin_client: AsyncClient, db: AsyncSession) -> None:
    response = await admin_client.put(
        "/api/email/settings",
        json={
            "enabled": True,
            "host": "127.0.0.1",
            "port": 2525,
            "security": "starttls",
            "auth": "none",
            "from_email": "sia@example.com",
        },
    )
    assert response.status_code == 200, response.text
    stored = await db.scalar(select(EmailSettings).where(EmailSettings.id == 1))
    assert stored is not None
    assert stored.enabled is True
    assert stored.port == 2525
    assert stored.source == "db"
    log = await admin_client.get("/api/audit?limit=50")
    assert log.status_code == 200
    actions = {item["action"] for item in log.json()["items"]}
    assert "email.settings_update" in actions


async def test_settings_rejects_header_injection_and_bad_port(
    admin_client: AsyncClient,
) -> None:
    bad_name = await admin_client.put(
        "/api/email/settings",
        json={
            "enabled": True,
            "host": "127.0.0.1",
            "from_email": "sia@example.com",
            "from_name": "Alice\r\nBcc: victim@example.com",
        },
    )
    assert bad_name.status_code == 422
    bad_port = await admin_client.put(
        "/api/email/settings",
        json={
            "enabled": True,
            "host": "127.0.0.1",
            "port": 70000,
            "from_email": "sia@example.com",
        },
    )
    assert bad_port.status_code == 422
    missing_host = await admin_client.put(
        "/api/email/settings",
        json={"enabled": True, "from_email": "sia@example.com"},
    )
    assert missing_host.status_code == 422


async def test_settings_accepts_dev_addresses_and_rejects_bad_ones(
    admin_client: AsyncClient,
) -> None:
    """user@localhost is fine for a self-hosted relay; garbage and real typos are not."""
    base = {
        "enabled": True,
        "host": "127.0.0.1",
        "port": 2525,
        "security": "none",
        "auth": "none",
        "from_email": "sia@localhost",
    }
    response = await admin_client.put("/api/email/settings", json=base)
    assert response.status_code == 200, response.text
    assert response.json()["from_email"] == "sia@localhost"
    response = await admin_client.put(
        "/api/email/settings", json={**base, "reply_to": "ops@localhost"}
    )
    assert response.status_code == 200, response.text
    for bad in ("no-at-sign", "@", "user@", "@domain", "user@@x", "user@bad domain"):
        response = await admin_client.put("/api/email/settings", json={**base, "from_email": bad})
        assert response.status_code == 422, f"{bad!r} should be rejected"


async def test_reset_hands_config_back_to_the_environment(
    admin_client: AsyncClient, db: AsyncSession
) -> None:
    """DELETE removes the DB singleton so env config wins again; the reset is audited."""
    response = await admin_client.put(
        "/api/email/settings",
        json={
            "enabled": True,
            "host": "127.0.0.1",
            "port": 2525,
            "security": "none",
            "auth": "none",
            "from_email": "sia@example.com",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["source"] == "db"
    response = await admin_client.delete("/api/email/settings")
    assert response.status_code == 200, response.text
    assert response.json() == {"reset": True, "source": "db"}
    read = await admin_client.get("/api/email/settings")
    assert read.status_code == 200
    # No row and no env config → the "not configured" placeholder, still source=db.
    assert read.json()["host"] is None
    audit = await admin_client.get("/api/audit?action=email.settings_reset&limit=10")
    assert audit.status_code == 200
    assert audit.json()["total"] == 1


async def test_presets_list(admin_client: AsyncClient) -> None:
    response = await admin_client.get("/api/email/presets")
    assert response.status_code == 200
    presets = response.json()
    codes = {item["code"] for item in presets}
    assert len(presets) >= 10
    assert {"gmail", "m365", "custom"} <= codes
    gmail = next(item for item in presets if item["code"] == "gmail")
    assert gmail["host"] == "smtp.gmail.com"
    assert gmail["port"] == 587
    assert gmail["security"] == "starttls"
    assert gmail["auth"] == "password"
    assert gmail["note"] and gmail["docs_url"]
    m365 = next(item for item in presets if item["code"] == "m365")
    assert m365["host"] == "smtp.office365.com"
    assert m365["auth"] == "password"
    custom = next(item for item in presets if item["code"] == "custom")
    assert custom["host"] is None


async def test_test_connection_reports_steps_and_verifies(
    admin_client: AsyncClient, db: AsyncSession
) -> None:
    server = SMTPServer(require_auth=True).start()
    try:
        payload = {
            "enabled": True,
            "host": "127.0.0.1",
            "port": server.port,
            "security": "none",
            "auth": "password",
            "username": "mailer",
            "secret": "app-password",
            "from_email": "sia@example.com",
        }
        saved = await admin_client.put("/api/email/settings", json=payload)
        assert saved.status_code == 200, saved.text
        response = await admin_client.post("/api/email/test-connection", json=payload)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["ok"] is True
        steps = {item["step"]: item["ok"] for item in body["steps"]}
        assert steps == {
            "resolve": True,
            "connect": True,
            "auth": True,
            "quit": True,
        }
        stored = await db.scalar(select(EmailSettings).where(EmailSettings.id == 1))
        assert stored is not None and stored.verified_at is not None
    finally:
        server.stop()


async def test_save_without_changes_keeps_verification(
    admin_client: AsyncClient, db: AsyncSession
) -> None:
    """A passing test stamps ``verified_at``; only a real change invalidates it.

    Regression: the save path used to clear ``verified_at`` on every save, so the
    operator flow "test (ok) -> save (identical)" showed *unverified* right after a
    green connection test. The UI never re-sends stored secrets, so an identical
    save reaches the backend with no ``secret`` field and ``changes: {}``.
    """
    server = SMTPServer(require_auth=True).start()
    try:
        payload = {
            "enabled": True,
            "host": "127.0.0.1",
            "port": server.port,
            "security": "none",
            "auth": "password",
            "username": "mailer",
            "secret": "app-password",
            "from_email": "sia@example.com",
        }
        saved = await admin_client.put("/api/email/settings", json=payload)
        assert saved.status_code == 200, saved.text
        tested = await admin_client.post("/api/email/test-connection", json=payload)
        assert tested.status_code == 200 and tested.json()["ok"] is True, tested.text
        stored = await db.scalar(select(EmailSettings).where(EmailSettings.id == 1))
        assert stored is not None and stored.verified_at is not None

        # Identical re-save without re-entering the secret (what the UI sends).
        identical = {key: value for key, value in payload.items() if key != "secret"}
        resaved = await admin_client.put("/api/email/settings", json=identical)
        assert resaved.status_code == 200, resaved.text
        await db.refresh(stored)
        assert stored.verified_at is not None, "an identical save wiped verified_at"

        # Re-entering the credential counts as a change: verification must be redone.
        retyped = await admin_client.put("/api/email/settings", json=payload)
        assert retyped.status_code == 200, retyped.text
        await db.refresh(stored)
        assert stored.verified_at is None, "secret re-entry kept a stale verification"

        # Test again, then a real field change clears the verification.
        tested2 = await admin_client.post("/api/email/test-connection", json=payload)
        assert tested2.status_code == 200 and tested2.json()["ok"] is True
        await db.refresh(stored)
        assert stored.verified_at is not None
        changed = {key: value for key, value in payload.items() if key != "secret"}
        changed["from_email"] = "other@example.com"
        changed_save = await admin_client.put("/api/email/settings", json=changed)
        assert changed_save.status_code == 200, changed_save.text
        await db.refresh(stored)
        assert stored.verified_at is None, "a real change kept a stale verification"
    finally:
        server.stop()


async def test_empty_oauth2_fields_do_not_invalidate_verification(
    admin_client: AsyncClient, db: AsyncSession
) -> None:
    """Empty OAuth2 fields stored as '' must not count as a change on every save.

    Regression: the change summary compared ``before["oauth2_tenant"]`` (raw ``''``)
    against ``row.oauth2_tenant or None``, so ``'' != None`` flagged every save as a
    change and wiped ``verified_at`` for any config with empty OAuth2 fields
    (e.g. the Custom preset, auth=none).
    """
    server = SMTPServer(require_auth=True).start()
    try:
        payload = {
            "enabled": True,
            "host": "127.0.0.1",
            "port": server.port,
            "security": "none",
            "auth": "none",
            "oauth2_tenant": "",
            "oauth2_client_id": "",
            "from_email": "sia@example.com",
        }
        saved = await admin_client.put("/api/email/settings", json=payload)
        assert saved.status_code == 200, saved.text
        tested = await admin_client.post("/api/email/test-connection", json=payload)
        assert tested.status_code == 200 and tested.json()["ok"] is True, tested.text
        stored = await db.scalar(select(EmailSettings).where(EmailSettings.id == 1))
        assert stored is not None and stored.verified_at is not None

        resaved = await admin_client.put("/api/email/settings", json=payload)
        assert resaved.status_code == 200, resaved.text
        await db.refresh(stored)
        assert stored.verified_at is not None, "empty-string OAuth2 fields still wipe verified_at"
    finally:
        server.stop()


async def test_test_connection_failure_is_actionable(
    admin_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import socket

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        closed_port = int(probe.getsockname()[1])
    response = await admin_client.post(
        "/api/email/test-connection",
        json={
            "enabled": True,
            "host": "127.0.0.1",
            "port": closed_port,
            "security": "none",
            "auth": "none",
            "from_email": "sia@example.com",
            "timeout_seconds": 2,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is False
    assert body["error_code"] in {"refused", "timeout"}
    assert body["message"]
    steps = {item["step"]: item["ok"] for item in body["steps"]}
    assert steps["resolve"] is True
    assert steps["connect"] is False


async def test_test_message_requires_configured_email(
    admin_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    empty = settings_service.ResolvedEmailConfig(
        enabled=False,
        preset="custom",
        host=None,
        port=None,
        security="none",
        auth="none",
        username=None,
        secret=None,
        oauth2_tenant=None,
        oauth2_client_id=None,
        oauth2_client_secret=None,
        oauth2_scope=None,
        oauth2_token_url=None,
        from_email=None,
        from_name=None,
        reply_to=None,
        envelope_from=None,
        helo_hostname=None,
        timeout_seconds=15,
        verify_tls=True,
        tls_ca_pem=None,
        headers={},
        dev_sink="none",
        source="db",
        verified_at=None,
        updated_by=None,
        updated_at=None,
    )
    monkeypatch.setattr(settings_service, "resolve_config", _async(empty))
    response = await admin_client.post(
        "/api/email/test-message", json={"to": "reviewer@example.com"}
    )
    assert response.status_code == 409


async def test_test_message_is_delivered_and_logged(admin_client: AsyncClient) -> None:
    server = SMTPServer().start()
    try:
        CAPTURED.clear()
        saved = await admin_client.put(
            "/api/email/settings",
            json={
                "enabled": True,
                "host": "127.0.0.1",
                "port": server.port,
                "security": "none",
                "auth": "none",
                "from_email": "sia@example.com",
            },
        )
        assert saved.status_code == 200, saved.text
        response = await admin_client.post(
            "/api/email/test-message", json={"to": "reviewer@example.com"}
        )
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["status"] == "sent"
        assert body["to"] == ["reviewer@example.com"]
        assert body["message_id"]
        assert len(CAPTURED) == 1
        assert CAPTURED[0]["to"] == ["reviewer@example.com"]
        messages = await admin_client.get("/api/email/messages")
        assert messages.status_code == 200
        page = messages.json()
        assert page["total"] >= 1
        assert set(page["items"][0]) == MESSAGE_KEYS
    finally:
        server.stop()


async def test_test_message_is_not_starved_by_an_older_pending_row(
    admin_client: AsyncClient,
) -> None:
    """A leftover pending row must not consume the test message's delivery slot."""
    from datetime import timedelta

    from app.db import SessionLocal
    from app.models.email import EmailMessage

    server = SMTPServer().start()
    try:
        CAPTURED.clear()
        saved = await admin_client.put(
            "/api/email/settings",
            json={
                "enabled": True,
                "host": "127.0.0.1",
                "port": server.port,
                "security": "none",
                "auth": "none",
                "from_email": "sia@example.com",
            },
        )
        assert saved.status_code == 200, saved.text
        # Older than anything the request creates, as a launch mail for a deleted campaign is.
        async with SessionLocal() as session:
            session.add(
                EmailMessage(
                    to=["gone@example.com"],
                    subject="Certification campaign started: deleted",
                    body_text="stale",
                    body_html="<p>stale</p>",
                    template_key="campaign_launched",
                    reference_type="campaign",
                    reference_id="1",
                    status="pending",
                    attempts=0,
                    next_attempt_at=utcnow() - timedelta(days=1),
                )
            )
            await session.commit()

        response = await admin_client.post(
            "/api/email/test-message", json={"to": "reviewer@example.com"}
        )
        assert response.status_code == 201, response.text
        assert response.json()["status"] == "sent", response.text
        assert [item["to"] for item in CAPTURED] == [["reviewer@example.com"]]
    finally:
        server.stop()


async def test_dev_sink_marks_the_test_message_skipped(admin_client: AsyncClient) -> None:
    saved = await admin_client.put(
        "/api/email/settings",
        json={
            "enabled": True,
            "host": "127.0.0.1",
            "port": 2525,
            "security": "none",
            "auth": "none",
            "from_email": "sia@example.com",
            "dev_sink": "outbox_only",
        },
    )
    assert saved.status_code == 200, saved.text
    response = await admin_client.post(
        "/api/email/test-message", json={"to": "reviewer@example.com"}
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "skipped"
    detail = await admin_client.get(f"/api/email/messages/{body['id']}")
    assert detail.status_code == 200
    assert detail.json()["skip_reason"] == "dev_sink"


async def test_message_list_filters_and_detail(admin_client: AsyncClient) -> None:
    for status in ("sent", "failed"):
        response = await admin_client.post(
            "/api/email/test-message", json={"to": f"{status}@example.com"}
        )
        assert response.status_code in (201, 409), response.text
    listing = await admin_client.get("/api/email/messages?status=failed")
    assert listing.status_code == 200
    body = listing.json()
    assert all(item["status"] == "failed" for item in body["items"])
    by_template = await admin_client.get("/api/email/messages?template=test_message")
    assert by_template.status_code == 200
    assert all(item["template_key"] == "test_message" for item in by_template.json()["items"])
    missing = await admin_client.get("/api/email/messages/999999")
    assert missing.status_code == 404


async def test_resend_requeues_and_audits(admin_client: AsyncClient, db: AsyncSession) -> None:
    db.add(
        EmailMessage(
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
        )
    )
    await db.commit()
    row = (await db.execute(select(EmailMessage))).scalar_one()
    response = await admin_client.post(f"/api/email/messages/{row.id}/resend")
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "pending"
    assert response.json()["attempts"] == 0
    missing = await admin_client.post("/api/email/messages/999999/resend")
    assert missing.status_code == 404


async def test_pump_endpoint_reports_stats(admin_client: AsyncClient) -> None:
    response = await admin_client.post("/api/email/pump")
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"claimed", "sent", "skipped", "failed", "retried", "cancelled"}


async def test_notification_settings_round_trip(admin_client: AsyncClient) -> None:
    read = await admin_client.get("/api/email/notification-settings")
    assert read.status_code == 200
    defaults = read.json()
    assert defaults["campaign_launched"] is True
    assert defaults["reminder_days_before"] == [7, 3, 1]
    updated = await admin_client.put(
        "/api/email/notification-settings",
        json={**defaults, "campaign_overdue": False, "reminder_days_before": [3, 1, 3, 7]},
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["campaign_overdue"] is False
    assert body["reminder_days_before"] == [7, 3, 1]
    bad = await admin_client.put(
        "/api/email/notification-settings",
        json={**defaults, "reminder_days_before": [0]},
    )
    assert bad.status_code == 422
