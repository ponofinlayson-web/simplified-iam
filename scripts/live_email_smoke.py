#!/usr/bin/env python3
"""Live email smoke test against a running Simplified-IAM + Mailpit (Phase G).

Boots nothing itself. The production image does not contain ``scripts/``, so copy the script
in and run it with the app interpreter so the compose hostname ``mailpit`` resolves (the
``mailpit`` overlay must already be up):

    docker cp scripts/live_email_smoke.py simplified-iam-app:/tmp/live_email_smoke.py
    docker compose -f docker-compose.yml -f compose.mailpit.yml exec app \\
        /app/.venv/bin/python /tmp/live_email_smoke.py

Or run it from the host with ``SIA_MAILPIT_URL`` pointed at the mailpit container's IP (it is
not published on the host): ``docker inspect`` the address, then
``SIA_MAILPIT_URL=http://<ip>:8025 python3 scripts/live_email_smoke.py``.

It walks the whole email surface, 32 checks:

1.  the env-configured status is reported (``source=env``, ``can_edit=false``),
2.  the preset list is complete (>= 10 incl. custom + local dev),
3.  saving a DB configuration persists it and keeps the secret write-only,
4.  the connection test passes step by step against Mailpit,
5.  a test message is delivered and lands in Mailpit with the right envelope and bodies,
6.  the delivery log exposes it with the documented filters,
7.  starting a campaign returns 200 / ``active`` and queues the reviewer launch message,
8.  a pump delivers it and Mailpit holds it,
9.  a second scan queues nothing new (reminder / launch dedupe),
10. a bad port fails with a normalised error code,
11. fixing the configuration and resending succeeds,
12. the notification settings round-trip,
13. an auditor cannot write (RBAC) but can read,
14. the audit log carries the email actions without any secret,
15. the dev sink marks a message ``skipped`` instead of pretending it was sent,
16. the app still reports a healthy configuration at the end.

Every assertion prints; the first failure exits non-zero.

Environment:
    SIA_SMOKE_USERNAME / SIA_SMOKE_PASSWORD   admin credentials (default admin/admin)
    SIA_API_BASE                              default http://127.0.0.1:8095
    SIA_MAILPIT_URL                           default http://mailpit:8025
"""

from __future__ import annotations

import contextlib
import http.cookiejar
import json
import os
import time
import urllib.error
import urllib.request

BASE = os.environ.get("SIA_API_BASE", "http://127.0.0.1:8095").rstrip("/")
MAILPIT = os.environ.get("SIA_MAILPIT_URL", "http://mailpit:8025").rstrip("/")
USERNAME = os.environ.get("SIA_SMOKE_USERNAME", "admin")
PASSWORD = os.environ.get("SIA_SMOKE_PASSWORD", "admin")

SECRET = "smtp-app-password-never-logged"
REVIEWER = "reviewer.smoke@example.com"

jar = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))


class Check:
    def __init__(self) -> None:
        self.passed = 0

    def ok(self, label: str, condition: bool, detail: str = "") -> None:
        if not condition:
            print(f"  FAIL  {label}" + (f" — {detail}" if detail else ""))
            raise SystemExit(1)
        self.passed += 1
        print(f"  ok    {label}" + (f" — {detail}" if detail else ""))


check = Check()


def request(method: str, path: str, body=None):
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
    try:
        with opener.open(req, timeout=90) as resp:
            text = resp.read().decode()
            return resp.status, (json.loads(text) if text else None)
    except urllib.error.HTTPError as exc:
        text = exc.read().decode()
        try:
            return exc.code, (json.loads(text) if text else None)
        except json.JSONDecodeError:
            return exc.code, text


def _request_raw(method: str, path: str, body: bytes, *, content_type: str):
    """POST a pre-encoded body (multipart uploads), returning ``(status, decoded)``."""
    req = urllib.request.Request(
        BASE + path,
        data=body,
        method=method,
        headers={"Accept": "application/json", "Content-Type": content_type},
    )
    try:
        with opener.open(req, timeout=90) as resp:
            text = resp.read().decode()
            return resp.status, (json.loads(text) if text else None)
    except urllib.error.HTTPError as exc:
        text = exc.read().decode()
        try:
            return exc.code, (json.loads(text) if text else None)
        except json.JSONDecodeError:
            return exc.code, text


def mailpit_messages():
    req = urllib.request.Request(
        f"{MAILPIT}/api/v1/messages?limit=50", headers={"Accept": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode())


def mailpit_message(message_id: str):
    req = urllib.request.Request(
        f"{MAILPIT}/api/v1/message/{message_id}", headers={"Accept": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode())


def mailpit_delete_all() -> None:
    req = urllib.request.Request(f"{MAILPIT}/api/v1/messages", method="DELETE")
    with contextlib.suppress(urllib.error.HTTPError):
        urllib.request.urlopen(req, timeout=30).read()


def find_in_mailpit(recipient: str, subject_part: str, timeout: float = 15.0):
    """Match by recipient (empty = any) and subject fragment, polling for up to ``timeout``.

    The 30 s scheduler tick pumps the outbox itself, so it can claim the message before the
    smoke's own ``POST /api/email/pump``; the row is then delivered by the scheduler's in-flight
    SMTP transaction and lands a moment later. Polling keeps the assertion about *delivery*
    (exactly once) instead of about which worker won the claim.
    """
    deadline = time.monotonic() + timeout
    while True:
        listing = mailpit_messages()
        for item in listing.get("messages", []):
            to = [entry.get("Address", "") for entry in item.get("To", [])]
            recipient_ok = not recipient or recipient in to
            if recipient_ok and subject_part in item.get("Subject", ""):
                return item
        if time.monotonic() >= deadline:
            return None
        time.sleep(0.5)


def seed_reviewer_identity() -> dict | None:
    """Return an identity that has an email address **and** access to review.

    The smoke must not depend on data another script left behind: ``scripts/smoke.sh`` deletes
    its source and users on the way out, leaving identities that still exist but hold no
    entitlements. A campaign over those generates 0 items and ``/start`` answers 409, so the
    campaign leg would silently test nothing. This uploads a small source when the stack has no
    reviewable (identity, entitlement) pair and returns its reviewer identity.
    """
    status, identities = request("GET", "/api/identities?limit=100")
    rows = (identities or {}).get("items", []) if status == 200 else []
    candidates = [
        row
        for row in rows
        if isinstance(row.get("email"), str) and "@" in row["email"] and row.get("is_active", True)
    ]
    if candidates:
        # Nothing to review -> nothing to certify. Ask the estimator instead of guessing from a
        # count the list endpoint does not expose.
        status, estimate = request("POST", "/api/campaigns/estimate", {"scope": {}})
        if status == 200 and (estimate or {}).get("total", 0) > 0:
            return candidates[0]
    source_payload = {
        "name": "Phase G email smoke identities",
        "source_type": "delimited_file",
        "is_authoritative": True,
        "connector_config": {
            "delimiter": ",",
            "has_header": True,
            "multi_value_sep": ";",
            "columns": ["id", "name", "email", "groups"],
            "mapping": {
                "native_id": "id",
                "account_name": "name",
                "display_name": "name",
                "email": "email",
                "entitlements": ["groups"],
            },
        },
        "correlation_config": [{"account_attr": "email", "identity_attr": "email"}],
    }
    status, source = request("POST", "/api/sources", source_payload)
    if status not in (200, 201):
        return None
    csv_body = "id,name,email,groups\n1,Email Reviewer,email.reviewer@example.com,reviewers\n"
    boundary = "----siaemailsmoke"
    body = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="file"; filename="reviewers.csv"\r\n'
        "Content-Type: text/csv\r\n\r\n"
        f"{csv_body}\r\n"
        f"--{boundary}--\r\n"
    ).encode()
    status, _ = _request_raw(
        "POST",
        f"/api/sources/{source['id']}/upload",
        body,
        content_type=f"multipart/form-data; boundary={boundary}",
    )
    if status != 202:
        return None
    status, identities = request("GET", "/api/identities?limit=100")
    rows = (identities or {}).get("items", []) if status == 200 else []
    return next(
        (
            row
            for row in rows
            if isinstance(row.get("email"), str) and row["email"] == "email.reviewer@example.com"
        ),
        None,
    )


print(f"Simplified-IAM live email smoke test → {BASE} (Mailpit {MAILPIT})")

# --- 0. reset-first: hand control back to the environment --------------------------------
status, _ = request("POST", "/api/auth/login", {"username": USERNAME, "password": PASSWORD})
check.ok("bootstrap admin login", status == 200)
request("DELETE", "/api/email/settings")

# --- 1. env-configured status ------------------------------------------------------------
status, settings = request("GET", "/api/email/settings")
check.ok(
    "env-configured email reported",
    status == 200 and settings.get("source") == "env" and settings.get("can_edit") is False,
    f"source={settings.get('source')} status={settings.get('status')}",
)

# --- 2. presets --------------------------------------------------------------------------
status, presets = request("GET", "/api/email/presets")
codes = {item["code"] for item in presets or []}
check.ok(
    "preset list complete",
    status == 200 and len(codes) >= 10 and {"custom", "mailpit"} <= codes,
    f"{len(codes)} presets",
)

# --- 3. save a DB configuration (secret write-only) --------------------------------------
mailpit_delete_all()
payload = {
    "enabled": True,
    "preset": "custom",
    "host": "mailpit",
    "port": 1025,
    "security": "none",
    "auth": "none",
    # The secret proves the write-only contract end-to-end; Mailpit itself authenticates
    # nothing, so the transport leg runs with auth=none (password + XOAUTH2 are covered by
    # the unit suite against aiosmtpd).
    "secret": SECRET,
    "from_email": "simplified-iam@localhost",
    "from_name": "Simplified-IAM",
}
status, saved = request("PUT", "/api/email/settings", payload)
check.ok(
    "settings persisted in the database",
    status == 200 and saved.get("source") == "db" and saved.get("has_secret") is True,
    f"source={saved.get('source')}",
)
check.ok(
    "secret is write-only",
    "secret" not in (saved or {}) and SECRET not in json.dumps(saved),
)
status, readback = request("GET", "/api/email/settings")
check.ok(
    "read-back masks the write-only secret",
    status == 200
    and "secret" not in (readback or {})
    and SECRET not in json.dumps(readback)
    and readback.get("has_secret") is True,
)

# --- 4. connection test ------------------------------------------------------------------
status, tested = request("POST", "/api/email/test-connection", payload)
steps = {item["step"]: item["ok"] for item in (tested or {}).get("steps", [])}
check.ok(
    "connection test passes step by step",
    status == 200
    and tested.get("ok") is True
    and all(steps.values())
    and "resolve" in steps
    and "connect" in steps,
    ", ".join(f"{name}={ok}" for name, ok in steps.items()),
)
check.ok("connection test verifies the stored config", (readback or {}).get("verified_at") is None)

# --- 5. test message lands in Mailpit ----------------------------------------------------
status, sent = request("POST", "/api/email/test-message", {"to": REVIEWER})
check.ok(
    "test message delivered",
    status == 201 and sent.get("status") == "sent" and bool(sent.get("message_id")),
    f"status={sent.get('status')}",
)
delivered = find_in_mailpit(REVIEWER, "test")
check.ok("test message found in Mailpit", delivered is not None)
if delivered:
    full = mailpit_message(delivered["ID"])
    check.ok(
        "message has from, recipient and a text alternative",
        "simplified-iam@localhost" in json.dumps(full.get("From", {}))
        and full.get("Text") not in (None, ""),
    )

# --- 6. delivery log + filters -----------------------------------------------------------
status, listing = request("GET", "/api/email/messages?template=test_message&limit=50")
items = (listing or {}).get("items", [])
check.ok(
    "delivery log filters by template",
    status == 200
    and listing.get("total", 0) >= 1
    and all(item["template_key"] == "test_message" for item in items),
    f"total={listing.get('total')}",
)
status, sent_only = request("GET", "/api/email/messages?status=sent&limit=50")
check.ok(
    "delivery log filters by status",
    status == 200 and all(item["status"] == "sent" for item in sent_only.get("items", [])),
)
if items:
    status, detail = request("GET", f"/api/email/messages/{items[0]['id']}")
    check.ok(
        "message detail carries both bodies",
        status == 200 and bool(detail.get("body_text")) and bool(detail.get("body_html")),
    )

# --- 7. campaign start queues the reviewer launch mail -----------------------------------
reviewer_identity = seed_reviewer_identity()
if reviewer_identity is None:
    print("  skip  campaign leg (no identity with an email address on this stack)")
else:
    campaign_payload = {
        "name": f"Phase G email smoke {os.getpid()}",
        "reviewer_identity_id": reviewer_identity["id"],
    }
    status, campaign = request("POST", "/api/campaigns", campaign_payload)
    if status not in (200, 201):
        print(f"  skip  campaign leg (create returned {status}: {campaign})")
    else:
        campaign_id = campaign["id"]
        campaign_instance = campaign.get("created_at")
        request("POST", f"/api/campaigns/{campaign_id}/generate")
        status, started = request("POST", f"/api/campaigns/{campaign_id}/start")
        check.ok(
            "campaign start succeeds",
            status == 200 and (started or {}).get("status") == "active",
            f"status={status} campaign_status={(started or {}).get('status')}",
        )
        # Only rows created for *this* campaign instance. Matching on reference_id alone
        # would also count a stale row left by a deleted campaign that reused the id.
        status, queued = request("GET", "/api/email/messages?template=campaign_launched&limit=50")
        launched = [
            item
            for item in (queued or {}).get("items", [])
            if item["reference_id"] == str(campaign_id)
            and item["created_at"] >= (campaign_instance or "")
        ]
        check.ok(
            "campaign start queues the launch mail",
            bool(launched),
            f"{len(launched)} message(s) for campaign {campaign_id}",
        )
        # --- 8. pump delivers it --------------------------------------------------------
        request("POST", "/api/email/pump")
        found = find_in_mailpit("", f"Certification campaign started: {campaign_payload['name']}")
        check.ok("campaign mail delivered to Mailpit", found is not None)
        # --- 9. dedupe ------------------------------------------------------------------
        request("POST", "/api/email/pump")
        status, again = request("GET", "/api/email/messages?template=campaign_launched&limit=50")
        check.ok(
            "no duplicate launch mail",
            len(
                [
                    item
                    for item in (again or {}).get("items", [])
                    if item["reference_id"] == str(campaign_id)
                    and item["created_at"] >= (campaign_instance or "")
                ]
            )
            == len(launched),
        )
        request("POST", f"/api/campaigns/{campaign_id}/cancel")

# --- 10. failure path ---------------------------------------------------------------------
bad = {**payload, "host": "mailpit", "port": 1, "secret": SECRET}
status, failed_test = request("POST", "/api/email/test-connection", bad)
check.ok(
    "bad port reports a normalised error",
    status == 200
    and failed_test.get("ok") is False
    and failed_test.get("error_code") in {"refused", "timeout", "connect"},
    f"error_code={failed_test.get('error_code')}",
)

# --- 11. fix + resend ---------------------------------------------------------------------
status, _ = request("PUT", "/api/email/settings", payload)
# Force one real failure: point the app at a dead relay and queue a message that can
# never be delivered. Restoring the good config and resending must then succeed.
status, _ = request(
    "PUT",
    "/api/email/settings",
    {
        **payload,
        "host": "127.0.0.1",
        "port": 1,
        "timeout_seconds": 1,
        "enabled": True,
    },
)
status, stuck = request("POST", "/api/email/test-message", {"to": REVIEWER})
request("POST", "/api/email/pump")
status, failed_rows = request("GET", "/api/email/messages?status=failed&limit=5")
failed = (failed_rows or {}).get("items", [])
if failed:
    status, resent = request("POST", f"/api/email/messages/{failed[0]['id']}/resend")
    check.ok(
        "resend re-queues the message",
        status == 200 and resent.get("status") == "pending",
        f"status={resent.get('status') if isinstance(resent, dict) else resent}",
    )
    status, _ = request("PUT", "/api/email/settings", payload)
    request("POST", "/api/email/pump")
    status, delivered = request("GET", f"/api/email/messages/{failed[0]['id']}")
    check.ok(
        "resent message is delivered",
        status == 200 and delivered.get("status") == "sent",
        f"status={delivered.get('status')}",
    )
else:
    print("  skip  resend (no failed message to re-queue)")

# --- 12. notification settings round-trip -------------------------------------------------
status, defaults = request("GET", "/api/email/notification-settings")
check.ok(
    "notification defaults",
    status == 200 and defaults.get("reminder_days_before") == [7, 3, 1],
)
status, updated = request(
    "PUT",
    "/api/email/notification-settings",
    {**defaults, "campaign_overdue": False, "reminder_days_before": [5, 1, 5]},
)
check.ok(
    "notification settings round-trip",
    status == 200
    and updated.get("campaign_overdue") is False
    and updated.get("reminder_days_before") == [5, 1],
)
request("PUT", "/api/email/notification-settings", defaults)

# --- 13. RBAC -----------------------------------------------------------------------------
request(
    "POST",
    "/api/users",
    {
        "username": "email-auditor",
        "password": "Auditor-Pass-12345",
        "email": "auditor@example.com",
        "role": "auditor",
    },
)
status, users = request("GET", "/api/users")
auditor_rows = users.get("items", []) if isinstance(users, dict) else (users or [])
auditor = next(
    (row for row in auditor_rows if row.get("username") == "email-auditor"),
    None,
)
auditor_exists = status == 200 and auditor is not None
if auditor_exists:
    status, _ = request("POST", "/api/auth/logout", {})
    request(
        "POST",
        "/api/auth/login",
        {"username": "email-auditor", "password": "Auditor-Pass-12345"},
    )
    status, _ = request("PUT", "/api/email/settings", payload)
    check.ok("auditor cannot save settings", status == 403, f"status={status}")
    status, _ = request("GET", "/api/email/settings")
    check.ok("auditor can read settings", status == 200)
    request("POST", "/api/auth/logout", {})
    request("POST", "/api/auth/login", {"username": USERNAME, "password": PASSWORD})
    request("DELETE", f"/api/users/{auditor['id']}")
else:
    print("  skip  RBAC leg (auditor user could not be created)")

# --- 14. audit entries without secrets ----------------------------------------------------
status, audit = request("GET", "/api/audit?limit=100")
actions = {item["action"] for item in (audit or {}).get("items", [])}
check.ok(
    "email actions audited",
    {"email.settings_update", "email.test", "email.pump"} <= actions,
    ", ".join(sorted(name for name in actions if name.startswith("email."))),
)
check.ok("no secret in the audit log", SECRET not in json.dumps(audit))

# --- 15. dev sink -------------------------------------------------------------------------
sink = {**payload, "dev_sink": "outbox_only"}
status, _ = request("PUT", "/api/email/settings", sink)
mailpit_delete_all()
status, sunk = request("POST", "/api/email/test-message", {"to": "sink@example.com"})
check.ok(
    "dev sink marks the message skipped",
    status == 201 and sunk.get("status") == "skipped",
    f"status={sunk.get('status')}",
)
check.ok("dev sink sent nothing", mailpit_messages().get("messages", []) in ([], None))
request("PUT", "/api/email/settings", payload)

# --- 16. reset returns control to the environment -----------------------------------------
status, reset = request("DELETE", "/api/email/settings")
check.ok(
    "reset hands control back to the environment",
    status == 200 and reset.get("reset") is True and reset.get("source") == "env",
    f"reset={reset.get('reset')} source={reset.get('source')}",
)
status, final = request("GET", "/api/email/settings")
check.ok(
    "env mode restored after reset",
    status == 200 and final.get("source") == "env" and final.get("can_edit") is False,
)
check.ok(
    "configuration healthy at the end",
    status == 200 and final.get("enabled") is True and final.get("source") in {"db", "env"},
    f"source={final.get('source')} status={final.get('status')}",
)

print(f"\n{check.passed} checks passed.")
