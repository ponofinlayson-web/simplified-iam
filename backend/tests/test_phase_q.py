"""Phase Q tests: webhooks/event stream, API keys, syslog export, ITSM sync, ingestion,
config export/import, launch links — all transport mocked, no live network."""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select

from app.core.audit import append_audit, verify_chain
from app.core.settings import get_settings
from app.models.identity import Identity
from app.models.integrations import (
    IngestedEvent,
    IngestionConnector,
    ItsmSyncQueue,
    Webhook,
    WebhookEvent,
)
from app.models.remediation import RemediationTask
from app.services import ingestion as ingestion_service
from app.services import itsm as itsm_service
from app.services import syslog_export
from app.services import webhooks as webhooks_service
from app.services.config_transfer import export_config, import_config
from app.services.events_catalog import event_matches
from tests.conftest import login

# ------------------------------------------------------------------ helpers
_REAL_ASYNC_CLIENT = httpx.AsyncClient  # captured before any test patches the module attr


def _mock_transport(monkeypatch, module, handler):
    """Point the module's ``httpx.AsyncClient`` at a MockTransport-backed client."""
    real_client = _REAL_ASYNC_CLIENT

    def factory(**kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(**kwargs)

    monkeypatch.setattr(module.httpx, "AsyncClient", factory)


@pytest.fixture
async def webhook(seeded_db):
    """One enabled webhook subscribed to everything, with a known signing secret."""
    row = Webhook(
        name="siem",
        url="https://siem.example.com/hook",
        enabled=True,
        events=["*"],
        secret="hook-secret",
        created_by="admin",
    )
    seeded_db.add(row)
    await seeded_db.commit()
    return row


async def _identity(seeded_db, username="quser", email="quser@example.com") -> Identity:
    row = Identity(username=username, display_name=username, email=email)
    seeded_db.add(row)
    await seeded_db.flush()
    return row


# ------------------------------------------------------------------ event catalog / matching
def test_event_matches_patterns():
    assert event_matches("campaign.launched", ["*"])
    assert event_matches("campaign.launched", ["campaign.*"])
    assert event_matches("campaign.launched", ["campaign.launched"])
    assert not event_matches("campaign.launched", ["source.*", "sync.run"])
    assert not event_matches("campaign.launched", [])
    assert event_matches("anything.at.all", ["*"])


# ------------------------------------------------------------------ emission hook + chain
async def test_emission_enqueues_and_chain_stays_green(seeded_db, webhook):
    await append_audit(
        seeded_db,
        actor="admin",
        action="campaign.launched",
        entity_type="campaign",
        entity_id=7,
        details={"name": "Q1 review"},
    )
    rows = (await seeded_db.execute(select(WebhookEvent))).scalars().all()
    assert len(rows) == 1
    assert rows[0].event_type == "campaign.launched"
    assert rows[0].status == "pending"
    assert rows[0].payload["entity_id"] == "7"
    assert rows[0].payload["details"] == {"name": "Q1 review"}
    assert rows[0].payload["hash"]
    result = await verify_chain(seeded_db)
    assert result["ok"] is True


async def test_emission_respects_subscription(seeded_db):
    db = seeded_db
    db.add(
        Webhook(name="narrow", url="https://siem.example.com/x", enabled=True, events=["source.*"])
    )
    await db.commit()
    await append_audit(db, actor="admin", action="campaign.launched", entity_type="campaign")
    await append_audit(db, actor="admin", action="source.create", entity_type="source")
    rows = (await db.execute(select(WebhookEvent))).scalars().all()
    assert [row.event_type for row in rows] == ["source.create"]


async def test_emission_rolls_back_with_the_write(seeded_db, webhook):
    await append_audit(seeded_db, actor="admin", action="campaign.launched", entity_type="campaign")
    await seeded_db.rollback()
    assert (await seeded_db.execute(select(WebhookEvent))).scalars().all() == []
    assert (await seeded_db.execute(select(Webhook))).scalars().all() != []


async def test_disabled_webhook_gets_nothing(seeded_db):
    seeded_db.add(
        Webhook(name="off", url="https://siem.example.com/x", enabled=False, events=["*"])
    )
    await seeded_db.commit()
    await append_audit(seeded_db, actor="admin", action="campaign.launched", entity_type="campaign")
    assert (await seeded_db.execute(select(WebhookEvent))).scalars().all() == []


# ------------------------------------------------------------------ delivery pump
async def test_pump_delivers_and_signs(seeded_db, webhook, monkeypatch):
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["event_type"] = request.headers.get("X-SIA-Event-Type")
        signature = request.headers.get("X-SIA-Signature") or ""
        expected = hmac.new(b"hook-secret", request.content, hashlib.sha256).hexdigest()
        seen["signature_ok"] = signature == f"sha256={expected}"
        seen["body"] = json.loads(request.content)
        return httpx.Response(200)

    _mock_transport(monkeypatch, webhooks_service, handler)
    await append_audit(seeded_db, actor="admin", action="campaign.launched", entity_type="campaign")
    stats = await webhooks_service.pump(seeded_db)
    row = (await seeded_db.execute(select(WebhookEvent))).scalar_one()
    assert row.status == "delivered", row.last_error
    assert stats["delivered"] == 1
    assert seen["url"] == "https://siem.example.com/hook"
    assert seen["signature_ok"] is True
    assert seen["event_type"] == "campaign.launched"
    assert seen["body"]["event"] == "campaign.launched"
    row = (await seeded_db.execute(select(WebhookEvent))).scalar_one()
    assert row.status == "delivered"
    assert row.attempts == 1
    assert webhook.last_delivery_at is not None


async def test_pump_retries_then_exhausts(seeded_db, webhook, monkeypatch):
    monkeypatch.setattr(webhooks_service, "DELIVERY_TIMEOUT_SECONDS", 1)
    attempts: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(1)
        return httpx.Response(500)

    _mock_transport(monkeypatch, webhooks_service, handler)
    await append_audit(seeded_db, actor="admin", action="campaign.launched", entity_type="campaign")
    row = (await seeded_db.execute(select(WebhookEvent))).scalar_one()
    # Drive attempts fast by shrinking the backoff for the test.
    monkeypatch.setattr(webhooks_service, "webhook_backoff", lambda attempts: timedelta(0))
    while row.status == "pending":
        await webhooks_service.pump(seeded_db)
        await seeded_db.refresh(row)
        if row.status == "pending" and row.attempts >= webhooks_service.WEBHOOK_MAX_ATTEMPTS:
            break
    await seeded_db.refresh(row)
    assert row.status == "exhausted"
    assert row.attempts == webhooks_service.WEBHOOK_MAX_ATTEMPTS
    assert row.last_error == "http_500"


# ------------------------------------------------------------------ API keys
async def test_api_key_lifecycle(admin_client, seeded_db):
    response = await admin_client.post("/api/auth/api-keys", json={"name": "CI", "role": "admin"})
    assert response.status_code == 201, response.text
    created = response.json()
    assert created["secret"].startswith("sia_")
    assert created["prefix"] in created["secret"]

    admin_client.cookies.clear()  # prove the key authenticates on its own

    # The secret works on an admin-only route.
    ok = await admin_client.get(
        "/api/config/export", headers={"Authorization": f"Bearer {created['secret']}"}
    )
    assert ok.status_code == 200
    # X-API-Key header works too.
    ok2 = await admin_client.get("/api/auth/api-keys", headers={"X-API-Key": created["secret"]})
    assert ok2.status_code == 200
    keys = ok2.json()["items"]
    assert keys[0]["prefix"] == created["prefix"]
    assert "secret" not in keys[0]

    # Back on the session cookie for the admin checks.
    await login(admin_client)
    users = await admin_client.get("/api/users")
    assert any(row["username"] == created["username"] for row in users.json())
    login_attempt = await admin_client.post(
        "/api/auth/login",
        json={"username": created["username"], "password": "whatever"},
    )
    assert login_attempt.status_code == 401

    # Audit entries exist.
    audit_rows = await admin_client.get("/api/audit?limit=10")
    actions = [row["action"] for row in audit_rows.json()["items"]]
    assert "api_key.created" in actions

    # Revoke → key stops working (the header is the only credential here).
    revoke = await admin_client.delete(f"/api/auth/api-keys/{created['id']}")
    assert revoke.status_code == 204
    admin_client.cookies.clear()
    blocked = await admin_client.get(
        "/api/config/export", headers={"Authorization": f"Bearer {created['secret']}"}
    )
    assert blocked.status_code == 401


async def test_api_key_role_is_enforced(admin_client, seeded_db):
    response = await admin_client.post(
        "/api/auth/api-keys", json={"name": "read-only", "role": "auditor"}
    )
    secret = response.json()["secret"]
    admin_client.cookies.clear()
    forbidden = await admin_client.get("/api/config/export", headers={"X-API-Key": secret})
    assert forbidden.status_code == 403
    allowed = await admin_client.get("/api/settings", headers={"X-API-Key": secret})
    assert allowed.status_code == 200


# ------------------------------------------------------------------ syslog export
async def test_syslog_format_line(seeded_db):
    settings = await syslog_export.resolve_settings(seeded_db)
    settings.enabled = True
    settings.host = "10.0.0.9"
    settings.port = 514
    await append_audit(seeded_db, actor="admin", action="source.create", entity_type="source")
    from app.models.audit import AuditEntry

    entry = (
        await seeded_db.execute(select(AuditEntry).order_by(AuditEntry.id.desc()).limit(1))
    ).scalar_one()
    line = syslog_export.format_line(entry, settings)
    assert line.startswith("<133>1 ")  # facility 16 * 8 + notice 5
    assert "simplified-iam" in line
    assert '[sia@48596 hash="' in line
    assert f'prev_hash="{entry.prev_hash}"' in line
    assert "admin source.create source" in line


async def test_syslog_warning_severity(seeded_db):
    settings = await syslog_export.resolve_settings(seeded_db)
    await append_audit(seeded_db, actor="admin", action="sync.run_failed", entity_type="run")
    from app.models.audit import AuditEntry

    entry = (
        await seeded_db.execute(select(AuditEntry).order_by(AuditEntry.id.desc()).limit(1))
    ).scalar_one()
    assert syslog_export.format_line(entry, settings).startswith("<132>1 ")  # 16*8 + warning 4


async def test_syslog_export_batch_udp(seeded_db, monkeypatch):
    settings = await syslog_export.resolve_settings(seeded_db)
    settings.enabled = True
    settings.host = "10.0.0.9"
    sent: list[str] = []
    monkeypatch.setattr(syslog_export, "_udp_sendto", lambda settings, line: sent.append(line))
    for _index in range(3):
        await append_audit(
            seeded_db, actor="admin", action="settings.update", entity_type="settings"
        )
    await seeded_db.commit()
    result = await syslog_export.export_batch(seeded_db)
    assert result["sent"] == 3
    assert len(sent) == 3
    second = await syslog_export.export_batch(seeded_db)
    assert second["sent"] == 0  # the cursor advanced


async def test_syslog_failed_batch_keeps_cursor(seeded_db, monkeypatch):
    async def failing_send(settings, lines):
        raise ConnectionError("refused")

    monkeypatch.setattr(syslog_export, "_send", failing_send)
    settings = await syslog_export.resolve_settings(seeded_db)
    settings.enabled = True
    settings.host = "10.0.0.9"
    settings.protocol = "tcp"
    await seeded_db.commit()
    await append_audit(seeded_db, actor="admin", action="settings.update", entity_type="settings")
    result = await syslog_export.export_batch(seeded_db)
    assert result["sent"] == 0
    assert "refused" in (result.get("error") or "")
    cursor = await syslog_export.syslog_cursor(seeded_db)
    assert cursor == 0
    second = await syslog_export.export_batch(seeded_db)
    assert second["sent"] == 0


def test_syslog_settings_validation():
    assert syslog_export.validate_settings(protocol="udp", facility=16) is None
    assert syslog_export.validate_settings(protocol="smtp", facility=16) is not None
    assert syslog_export.validate_settings(protocol="udp", facility=3) is not None


# ------------------------------------------------------------------ ITSM
def _itsm_row(seeded_db, **overrides):
    from app.models.integrations import ItsmConfig

    fields = {
        "name": "dev-snow",
        "kind": "servicenow",
        "base_url": "https://snow.example.com",
        "username": "svc",
        "credential": "token",
        "table": "incident",
        "enabled": True,
        "sync_on_create": True,
    }
    fields.update(overrides)
    row = ItsmConfig(**fields)
    seeded_db.add(row)
    return row


async def test_task_transitions_enqueue_itsm(seeded_db):
    _itsm_row(seeded_db)
    user = await _identity(seeded_db)
    task = RemediationTask(kind="remove", identity_id=user.id, status="open")
    seeded_db.add(task)
    await seeded_db.flush()
    from app.services.itsm import enqueue_for_task

    await enqueue_for_task(seeded_db, task, "create")
    queued = (await seeded_db.execute(select(ItsmSyncQueue))).scalars().all()
    assert len(queued) == 1
    assert queued[0].operation == "create"
    assert queued[0].payload["correlation_id"] == f"sia-task-{task.id}"


async def test_itsm_pump_servicenow_create(seeded_db, monkeypatch):
    row = _itsm_row(seeded_db)
    await seeded_db.commit()
    user = await _identity(seeded_db)
    task = RemediationTask(kind="remove", identity_id=user.id, status="open")
    seeded_db.add(task)
    await seeded_db.flush()
    await itsm_service.enqueue_for_task(seeded_db, task, "create")

    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(201, json={"result": {"sys_id": "abc123", "number": "INC001"}})

    _mock_transport(monkeypatch, itsm_service, handler)
    stats = await itsm_service.pump(seeded_db)
    assert stats["done"] == 1
    await seeded_db.refresh(task)
    assert task.external_system == "servicenow"
    assert task.external_ref == "abc123"
    assert task.external_url.endswith("/incident.do?sys_id=abc123")
    assert "api/now/table/incident" in str(calls[0].url)
    queue_row = (await seeded_db.execute(select(ItsmSyncQueue))).scalar_one()
    assert queue_row.status == "done"
    # The success was audited.
    from app.models.audit import AuditEntry

    audit_actions = (
        (await seeded_db.execute(select(AuditEntry.action).order_by(AuditEntry.id.desc()).limit(3)))
        .scalars()
        .all()
    )
    assert "remediation.external_synced" in audit_actions
    assert row.id  # keep the row referenced


async def test_itsm_pump_jira_close(seeded_db, monkeypatch):
    _itsm_row(seeded_db, kind="jira", project="SIA", issue_type="Task", name="jira")
    user = await _identity(seeded_db)
    task = RemediationTask(
        kind="remove",
        identity_id=user.id,
        status="done",
        external_system="jira",
        external_ref="SIA-1",
    )
    seeded_db.add(task)
    await seeded_db.flush()
    await itsm_service.enqueue_for_task(seeded_db, task, "close")

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url).endswith("/transitions") and request.method == "GET":
            return httpx.Response(
                200,
                json={"transitions": [{"id": "31", "name": "Done"}, {"id": "11", "name": "Start"}]},
            )
        if "/transitions" in str(request.url) and request.method == "POST":
            return httpx.Response(204)
        return httpx.Response(200, json={})

    _mock_transport(monkeypatch, itsm_service, handler)
    stats = await itsm_service.pump(seeded_db)
    assert stats["done"] == 1
    await seeded_db.refresh(task)
    assert task.external_status == "closed"


async def test_itsm_status_pull(seeded_db, monkeypatch):
    _itsm_row(seeded_db)
    await seeded_db.commit()
    user = await _identity(seeded_db)
    task = RemediationTask(
        kind="remove",
        identity_id=user.id,
        status="open",
        external_system="servicenow",
        external_ref="abc123",
    )
    seeded_db.add(task)
    await seeded_db.flush()

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        return httpx.Response(200, json={"result": {"state": "In Progress"}})

    _mock_transport(monkeypatch, itsm_service, handler)
    await itsm_service.pump(seeded_db)
    await seeded_db.refresh(task)
    assert task.external_status == "In Progress"
    assert task.external_synced_at is not None


async def test_itsm_test_connection(seeded_db, monkeypatch):
    row = _itsm_row(seeded_db)
    await seeded_db.commit()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"result": []})

    _mock_transport(monkeypatch, itsm_service, handler)
    ok, error = await itsm_service.test_connection(seeded_db, row)
    assert ok is True and error is None
    bad = _itsm_row(
        seeded_db, name="bad", kind="jira", base_url="https://jira.example.com", project="P"
    )
    seeded_db.add(bad)
    await seeded_db.commit()

    def failing(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401)

    _mock_transport(monkeypatch, itsm_service, failing)
    ok2, error2 = await itsm_service.test_connection(seeded_db, bad)
    assert ok2 is False and "401" in (error2 or "")


def test_itsm_validate_config():
    assert itsm_service.validate_config(kind="servicenow", base_url="https://x.example.com") is None
    assert (
        itsm_service.validate_config(kind="bugzilla", base_url="https://x.example.com") is not None
    )
    assert itsm_service.validate_config(kind="jira", base_url="http://x.example.com") is not None


def test_itsm_http_base_url_needs_demo_mode(monkeypatch):
    """``http://`` base URLs are a demo-mode opt-in on the private-URLs switch."""
    assert itsm_service.validate_config(kind="servicenow", base_url="https://x.example.com") is None
    assert itsm_service.validate_config(kind="servicenow", base_url="http://mock:8080") is not None
    monkeypatch.setattr(get_settings(), "allow_private_urls", True)
    assert itsm_service.validate_config(kind="servicenow", base_url="http://mock:8080") is None


# ------------------------------------------------------------------ ingestion
def _fake_send(responses: dict[str, httpx.Response] | None = None, calls=None):
    """A send() that answers from a table of (method-prefix, url-contains) keys."""
    table = responses or {}

    async def send(url, *, method="GET", **kwargs):
        if calls is not None:
            calls.append({"url": url, "method": method, **kwargs})
        for key, response in table.items():
            if key in str(url):
                return response
        raise AssertionError(f"no fake response for {method} {url}")

    return send


async def test_fetch_entra(seeded_db):
    connector = IngestionConnector(
        name="entra",
        kind="entra_signins",
        config={"tenant_id": "t1", "client_id": "c1"},
        credential=json.dumps({"client_secret": "s"}),
        enabled=True,
    )
    seeded_db.add(connector)
    await seeded_db.commit()
    token_response = httpx.Response(200, json={"access_token": "tok"})
    logs_response = httpx.Response(
        200,
        json={
            "value": [
                {
                    "id": "e1",
                    "createdDateTime": "2027-01-02T10:00:00.000Z",
                    "userPrincipalName": "alice@example.com",
                    "ipAddress": "1.2.3.4",
                    "appDisplayName": "Office 365",
                    "status": {"errorCode": 0},
                },
                {
                    "id": "e2",
                    "createdDateTime": "2027-01-02T10:05:00.000Z",
                    "userPrincipalName": "bob@corp.example",
                    "status": {"errorCode": 50076},
                },
            ]
        },
    )
    send = _fake_send({"oauth2": token_response, "signIns": logs_response})
    events, cursor = await ingestion_service.fetch_entra(connector, send)
    assert len(events) == 2
    assert events[0]["action"] == "signin.success"
    assert events[1]["action"] == "signin.error"
    assert cursor["since"].startswith("2027-01-02T10:05:00")


async def test_fetch_okta_paging(seeded_db):
    connector = IngestionConnector(
        name="okta",
        kind="okta",
        config={"domain": "example.okta.com"},
        credential=json.dumps({"token": "t"}),
        enabled=True,
    )
    seeded_db.add(connector)
    await seeded_db.commit()
    page1 = httpx.Response(
        200,
        json=[
            {
                "eventId": "o1",
                "eventType": "user.session.start",
                "published": "2027-01-02T09:00:00.000Z",
                "actor": {"login": "alice@example.com"},
                "client": {"ipAddress": "5.6.7.8"},
                "outcome": {"result": "SUCCESS"},
                "target": [{"displayName": "alice@example.com", "type": "User"}],
            }
        ],
        headers={"Link": '<https://example.okta.com/api/v1/logs?after=o1>; rel="next"'},
    )
    page2 = httpx.Response(
        200,
        json=[
            {
                "eventId": "o2",
                "eventType": "application.user_login",
                "published": "2027-01-02T09:30:00.000Z",
                "actor": {"login": "bob@corp.example"},
            }
        ],
    )
    send = _fake_send({"after=o1": page2, "since=": page1})
    events, cursor = await ingestion_service.fetch_okta(connector, send)
    assert [event["external_id"] for event in events] == ["o1", "o2"]
    assert events[0]["target"] == "alice@example.com"
    assert cursor["since"].startswith("2027-01-02T09:30:00")


async def test_fetch_okta_keeps_an_explicit_http_scheme(seeded_db, monkeypatch):
    """``http://`` in the domain config is kept verbatim (demo opt-in; https is the default)."""
    monkeypatch.setattr(get_settings(), "allow_private_urls", True)
    connector = IngestionConnector(
        name="okta-mock",
        kind="okta",
        config={"domain": "http://mock-integrations:8080"},
        credential=json.dumps({"token": "t"}),
        enabled=True,
    )
    seeded_db.add(connector)
    await seeded_db.commit()
    calls: list[dict] = []
    page = httpx.Response(
        200,
        json=[
            {
                "eventId": "m1",
                "eventType": "user.session.start",
                "published": "2027-01-02T09:00:00.000Z",
                "actor": {"login": "alice@example.com"},
            }
        ],
    )
    events, _ = await ingestion_service.fetch_okta(connector, _fake_send({"since=": page}, calls))
    assert calls and calls[0]["url"].startswith("http://mock-integrations:8080/api/v1/logs?since=")
    assert [event["external_id"] for event in events] == ["m1"]


async def test_fetch_cloudtrail_sigv4(seeded_db):
    connector = IngestionConnector(
        name="ct",
        kind="cloudtrail",
        config={"region": "eu-west-1"},
        credential=json.dumps({"access_key_id": "AKIAX", "secret_access_key": "shhh"}),
        enabled=True,
    )
    seeded_db.add(connector)
    await seeded_db.commit()
    events_payload = {
        "Events": [
            {
                "EventId": "ct1",
                "EventName": "CreateUser",
                "EventSource": "iam.amazonaws.com",
                "EventTime": "2027-01-02T08:00:00Z",
                "Username": "bob",
                "CloudTrailEvent": json.dumps(
                    {"sourceIPAddress": "9.9.9.9", "userIdentity": {"userName": "bob"}}
                ),
            }
        ]
    }
    calls: list[dict] = []
    send = _fake_send({"cloudtrail": httpx.Response(200, json=events_payload)}, calls)
    events, cursor = await ingestion_service.fetch_cloudtrail(connector, send)
    assert events[0]["action"] == "CreateUser"
    assert events[0]["actor"] == "bob"
    assert events[0]["actor_ip"] == "9.9.9.9"
    request = calls[0]
    assert request["headers"]["X-Amz-Target"].endswith("LookupEvents")
    assert request["headers"]["Authorization"].startswith("AWS4-HMAC-SHA256")
    assert "eu-west-1/cloudtrail" in request["headers"]["Authorization"]
    assert cursor["start"] == cursor["end"]


async def test_pull_connector_dedupes_and_correlates(seeded_db):
    seeded_db.add(Identity(username="alice", display_name="Alice", email="alice@example.com"))
    connector = IngestionConnector(
        name="okta2",
        kind="okta",
        config={"domain": "example.okta.com"},
        credential=json.dumps({"token": "t"}),
        enabled=True,
    )
    seeded_db.add(connector)
    await seeded_db.commit()
    page = httpx.Response(
        200,
        json=[
            {
                "eventId": "x1",
                "eventType": "user.session.start",
                "published": "2027-01-02T09:00:00.000Z",
                "actor": {"login": "alice@example.com"},
            }
        ],
    )
    send = _fake_send({"since=": page})
    first = await ingestion_service.pull_connector(seeded_db, connector, send=send)
    assert first["inserted"] == 1
    second = await ingestion_service.pull_connector(seeded_db, connector, send=send)
    assert second["duplicates"] == 1
    assert second["inserted"] == 0
    row = (await seeded_db.execute(select(IngestedEvent))).scalar_one()
    assert row.identity_id is not None
    assert connector.cursor["since"].startswith("2027-01-02T09:00:00")
    assert connector.last_error is None


def test_ingestion_validation():
    assert ingestion_service.validate_config("okta", {"domain": "x.okta.com"}) is None
    assert ingestion_service.validate_config("okta", {}) is not None
    assert ingestion_service.validate_config("ntpd", {}) is not None
    assert ingestion_service.validate_credential("cloudtrail", {"access_key_id": "a"}) is not None
    assert (
        ingestion_service.validate_credential(
            "cloudtrail", {"access_key_id": "a", "secret_access_key": "b"}
        )
        is None
    )


# ------------------------------------------------------------------ config transfer
async def test_export_has_no_secrets(seeded_db, file_source_payload):
    from app.models.source import DataSource

    seeded_db.add(
        DataSource(
            name="Employees",
            source_type="delimited_file",
            connector_config=file_source_payload["connector_config"],
            connector_secret="super-secret",
        )
    )
    seeded_db.add(
        Webhook(
            name="w",
            url="https://siem.example.com/x",
            events=["*"],
            enabled=True,
            secret="whsec",
        )
    )
    await seeded_db.commit()
    envelope = await export_config(seeded_db)
    assert envelope["schema_version"] == 1
    data = envelope["data"]
    assert set(data) == {
        "sources",
        "notification_rules",
        "routing",
        "automation_rules",
        "webhooks",
        "syslog",
        "itsm_configs",
        "ingestion_connectors",
        "launch_links",
    }
    exported_source = data["sources"][0]
    assert "connector_secret" not in exported_source
    assert "secret" not in data["webhooks"][0]


async def test_import_roundtrip(admin_client, file_source_payload):
    # Seed one source, export, wipe, import.
    create = await admin_client.post("/api/sources", json=file_source_payload)
    assert create.status_code in (200, 201), create.text
    export_response = await admin_client.get("/api/config/export")
    assert export_response.status_code == 200
    envelope = export_response.json()
    assert any(s["name"] == "Employees" for s in envelope["data"]["sources"])

    # dry_run reports but writes nothing.
    dry = await admin_client.post(
        "/api/config/import",
        json={
            "schema_version": 1,
            "data": envelope["data"],
            "dry_run": True,
            "overwrite": False,
        },
    )
    assert dry.status_code == 200
    report = dry.json()
    assert report["dry_run"] is True
    assert report["sections"]["sources"]["skipped"] == 1

    # Real import with overwrite updates the existing row (url unchanged → updated).
    envelope["data"]["sources"][0]["description"] = "imported"
    real = await admin_client.post(
        "/api/config/import",
        json={
            "schema_version": 1,
            "data": envelope["data"],
            "dry_run": False,
            "overwrite": True,
        },
    )
    assert real.status_code == 200
    assert real.json()["sections"]["sources"]["updated"] == 1
    audit_rows = await admin_client.get("/api/audit?limit=10")
    actions = [row["action"] for row in audit_rows.json()["items"]]
    assert "config.exported" in actions and "config.imported" in actions


async def test_import_rejects_unknown_version(seeded_db):
    with pytest.raises(ValueError):
        await import_config(
            seeded_db,
            {"schema_version": 99, "data": {}},
            dry_run=False,
            overwrite=False,
        )


# ------------------------------------------------------------------ launch links (API)
async def test_launch_link_flow(admin_client):
    created = await admin_client.post(
        "/api/launch-links",
        json={"name": "Jira", "url": "https://jira.example.com/browse", "enabled": True},
    )
    assert created.status_code == 201, created.text
    link = created.json()
    assert link["launch_count"] == 0

    launched = await admin_client.post(f"/api/launch-links/{link['id']}/launch")
    assert launched.status_code == 200
    assert launched.json()["url"] == link["url"]
    detail = (await admin_client.get("/api/launch-links")).json()
    assert detail["items"][0]["launch_count"] == 1
    assert detail["items"][0]["last_launched_at"] is not None

    launches = await admin_client.get(f"/api/launch-links/{link['id']}/launches")
    assert launches.status_code == 200
    assert launches.json()["total"] == 1
    assert launches.json()["items"][0]["launched_by"] == "admin"

    audit_rows = await admin_client.get("/api/audit?limit=10")
    actions = [row["action"] for row in audit_rows.json()["items"]]
    assert "launch_link.launched" in actions

    rejected = await admin_client.post(
        "/api/launch-links",
        json={"name": "bad", "url": "javascript:alert(1)"},
    )
    assert rejected.status_code == 400
    deleted = await admin_client.delete(f"/api/launch-links/{link['id']}")
    assert deleted.status_code == 204
    assert (await admin_client.get("/api/launch-links")).json()["total"] == 0


# ------------------------------------------------------------------ webhooks API
async def test_webhook_api_and_events(admin_client):
    created = await admin_client.post(
        "/api/webhooks",
        json={"name": "hook", "url": "https://siem.example.com/hook", "events": ["campaign.*"]},
    )
    assert created.status_code == 201, created.text
    hook = created.json()
    assert hook["has_secret"] is False

    listed = (await admin_client.get("/api/webhooks")).json()
    assert listed["total"] == 1

    updated = await admin_client.put(
        f"/api/webhooks/{hook['id']}",
        json={"enabled": False, "secret": "shhh"},
    )
    assert updated.status_code == 200
    assert updated.json()["enabled"] is False
    assert updated.json()["has_secret"] is True

    catalog = (await admin_client.get("/api/events/catalog")).json()
    assert any(entry["domain"] == "campaign" for entry in catalog)

    empty = (await admin_client.get("/api/events")).json()
    assert empty["total"] == 0

    deliveries = await admin_client.get(f"/api/webhooks/{hook['id']}/deliveries")
    assert deliveries.status_code == 200

    audit_rows = await admin_client.get("/api/audit?limit=10")
    actions = [row["action"] for row in audit_rows.json()["items"]]
    assert {"webhook.created", "webhook.updated"} <= set(actions)
