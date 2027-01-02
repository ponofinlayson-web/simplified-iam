"""Live Phase Q integrations smoke — runs INSIDE the app container (compose overlay).

Proves, against a running stack started with ``compose.integrations.yml``:

- webhook delivery to the mock receiver (signed payload + scheduler-pumped outbox row),
- API-key auth as machine principals (Bearer, RBAC enforced, no cookies),
- syslog settings + validation + a failing test probe (no collector in the mock),
- ServiceNow create/close/pull against the mock and the per-task external-sync route,
- Okta ingestion pull from the mock (dedupe + identity correlation + auth failure),
- recorded launch links, and configuration export/import (secrets never exported).

Usage (from the worktree root):

    docker compose -f docker-compose.yml -f compose.integrations.yml up -d --build
    docker compose -f docker-compose.yml -f compose.integrations.yml cp \
        scripts/live_integrations_smoke.py app:/tmp/smoke.py
    docker compose -f docker-compose.yml -f compose.integrations.yml exec app \
        /app/.venv/bin/python /tmp/smoke.py

Exit code 0 = every check passed; 1 = first failure printed.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import sqlite3
import sys
import time
from datetime import UTC, datetime, timedelta

import httpx

BASE = "http://localhost:8095"
MOCK = "http://mock-integrations:8080"
PASSWORD = "Q-Smoke-Pass-1"
RUN = datetime.now(UTC).strftime("%H%M%S")

# The sample directory, embedded so the production image (no sample-data/) still seeds it.
CSV_CONTENT = (
    "id,name,email,manager,department,title,location,groups\n"
    '1,"Alice Anderson",alice@example.com,,Engineering,"VP Engineering",SF,'
    '"admins;engineering;all-staff"\n'
    '2,"Bob Brown",bob@example.com,alice@example.com,Engineering,"Staff Engineer",SF,'
    '"engineering;all-staff"\n'
    '3,"Cara Chen",cara@example.com,alice@example.com,Engineering,"Senior Engineer",SF,'
    '"engineering;all-staff"\n'
    '4,"Diego Diaz",diego@example.com,alice@example.com,Engineering,"Engineer",SF,'
    '"engineering;all-staff"\n'
    '5,"Eva Evans",eva@example.com,alice@example.com,Engineering,"Engineer",Remote,'
    '"engineering;all-staff"\n'
)

SOURCE_CONFIG = {
    "delimiter": ",",
    "has_header": True,
    "encoding": "utf-8",
    "mapping": {
        "native_id": "id",
        "account_name": "email",
        "display_name": "name",
        "email": "email",
        "manager": "manager",
        "department": "department",
        "title": "title",
        "location": "location",
        "entitlements": ["groups"],
    },
}


class Check:
    def __init__(self) -> None:
        self.passed = 0

    def ok(self, label: str, condition: bool, detail: str = "") -> None:
        if not condition:
            print(f"  FAIL  {label}" + (f" — {detail}" if detail else ""))
            sys.exit(1)
        self.passed += 1
        print(f"  ok    {label}" + (f" — {detail}" if detail else ""))


check = Check()
client = httpx.Client(base_url=BASE, timeout=60)  # cookie session (admin)
bare = httpx.Client(base_url=BASE, timeout=60)  # no cookies: API-key checks


def request(method: str, path: str, body=None, **kwargs):
    if body is not None:
        kwargs["json"] = body
    response = client.request(method, path, **kwargs)
    try:
        return response.status_code, response.json()
    except ValueError:
        return response.status_code, response.text


def bearer(method: str, path: str, secret: str):
    response = bare.request(method, path, headers={"Authorization": f"Bearer {secret}"})
    try:
        return response.status_code, response.json()
    except ValueError:
        return response.status_code, response.text


def mock_get(path: str):
    response = bare.get(MOCK + path)
    return response.json()


def hook_signature_ok(body: str, headers: dict) -> bool:
    expected = hmac.new(b"hook-secret", body.encode("utf-8"), hashlib.sha256).hexdigest()
    sent = headers.get("x-sia-signature") or ""
    return sent == f"sha256={expected}"


print(f"Simplified-IAM Phase Q integrations smoke → {BASE} (mock {MOCK})")

# ---------------------------------------------------------------- 1. health + mock reset
bare.post(MOCK + "/admin/reset")
status, health = request("GET", "/api/health")
check.ok(
    "GET /api/health",
    status == 200 and health.get("status") == "ok",
    f"version {health.get('version')}",
)
check.ok(
    "the stack is the Phase Q release", health.get("version") == "1.8.0", str(health.get("version"))
)

# The scheduler pump claims the OLDEST due rows (25 per tick); earlier smoke runs leave a
# pending backlog that would delay this run's own row past the poll window. Dev-only reset.
conn = sqlite3.connect("/app/data/simplified-iam.db")
cleared = conn.execute("DELETE FROM webhook_events WHERE status IN ('pending', 'sending')").rowcount
conn.commit()
conn.close()
print(f"  ok    cleared {cleared} stale pending webhook rows from earlier runs")
status, setup = request("GET", "/api/setup/status")
if status == 200 and setup.get("needs_setup"):
    status, _ = request("POST", "/api/setup", {"username": "admin", "password": PASSWORD})
    check.ok("POST /api/setup (first admin)", status == 201)
else:
    # The dev bootstrap may have created admin/admin; rotate it to the smoke password.
    status, _ = request("POST", "/api/auth/login", {"username": "admin", "password": "admin"})
    if status == 200:
        status, _ = request(
            "POST",
            "/api/auth/change-password",
            {"current_password": "admin", "new_password": PASSWORD},
        )
        check.ok("rotated the dev bootstrap password", status == 200)
        request("POST", "/api/auth/logout")
status, _ = request("POST", "/api/auth/login", {"username": "admin", "password": PASSWORD})
check.ok("admin login", status == 200)

# ---------------------------------------------------------------- 3. webhooks
status, hook = request(
    "POST",
    "/api/webhooks",
    {
        "name": f"Smoke SIEM {RUN}",
        "url": MOCK + "/hook",
        "events": ["webhook.created", "webhook.tested", "remediation.*"],
        "secret": "hook-secret",
        "enabled": True,
    },
)
check.ok("POST /api/webhooks", status == 201 and hook.get("id"), f"id={hook.get('id')}")
webhook_id = hook["id"]
check.ok("the secret is never echoed back", "hook-secret" not in json.dumps(hook))

status, test_result = request("POST", f"/api/webhooks/{webhook_id}/test")
check.ok(
    "POST /api/webhooks/{id}/test delivers synchronously",
    status == 200 and test_result.get("ok") is True,
)

hook_last = bare.get(MOCK + "/hook/last").json()
last = hook_last.get("last") or {}
check.ok(
    "the mock received the test payload",
    int(hook_last.get("count", 0)) >= 1,
    f"count={hook_last.get('count')}",
)
check.ok(
    "X-SIA-Event-Type marks the test",
    (last.get("headers") or {}).get("x-sia-event-type") == "webhook.tested",
)
check.ok(
    "X-SIA-Signature is a valid HMAC over the raw body",
    hook_signature_ok(last.get("body") or "", last.get("headers") or {}),
)

deadline = time.monotonic() + 75
delivered = False
while time.monotonic() < deadline:
    status, events = request("GET", f"/api/events?webhook_id={webhook_id}&limit=100")
    rows = [row for row in events.get("items", []) if row.get("event_type") == "webhook.created"]
    if any(row.get("status") == "delivered" for row in rows):
        delivered = True
        break
    time.sleep(3)
check.ok("the scheduler pumped the queued webhook.created row", delivered, "polled ≤75s")

# ---------------------------------------------------------------- 4. API keys (machine principals)
status, admin_key = request(
    "POST", "/api/auth/api-keys", {"name": f"smoke-ci-{RUN}", "role": "admin"}
)
check.ok("POST /api/auth/api-keys (admin role)", status == 201 and admin_key.get("secret"))
status, audit_key = request(
    "POST", "/api/auth/api-keys", {"name": f"smoke-audit-{RUN}", "role": "auditor"}
)
check.ok("POST /api/auth/api-keys (auditor role)", status == 201 and audit_key.get("secret"))
admin_secret, audit_secret = admin_key["secret"], audit_key["secret"]

status, settings = bearer("GET", "/api/audit/syslog/settings", audit_secret)
check.ok(
    "auditor API key reads syslog settings (Bearer, no cookie)", status == 200, f"HTTP {status}"
)
status, _ = bearer("GET", "/api/config/export", audit_secret)
check.ok("auditor API key cannot export configuration", status == 403, f"HTTP {status}")
status, envelope = bearer("GET", "/api/config/export", admin_secret)
check.ok(
    "admin API key exports configuration", status == 200 and envelope.get("schema_version") == 1
)

# ---------------------------------------------------------------- 5. syslog settings
status, saved = request(
    "PUT",
    "/api/audit/syslog/settings",
    {
        "enabled": True,
        "host": "syslog-smoke.invalid",
        "port": 514,
        "protocol": "udp",
        "facility": 16,
        "app_name": "sia-smoke",
        "max_batch": 100,
    },
)
check.ok("PUT /api/audit/syslog/settings", status == 200 and saved.get("enabled") is True)
check.ok(
    "the export cursor is exposed",
    isinstance(saved.get("cursor"), int),
    f"cursor={saved.get('cursor')}",
)
status, _ = request(
    "PUT", "/api/audit/syslog/settings", {"enabled": False, "host": "h", "facility": 99}
)
check.ok("an invalid facility is rejected", status == 422, f"HTTP {status}")
status, probe = request("POST", "/api/audit/syslog/test")
check.ok(
    "syslog test reports a delivery failure for an unresolvable host",
    status == 200 and probe.get("ok") is False,
)

# ---------------------------------------------------------------- 6. ITSM connection
# Created BEFORE the revocation so the task transition has an enabled config to enqueue against.
status, itsm = request(
    "POST",
    "/api/integrations/itsm",
    {
        "name": f"Mock ServiceNow {RUN}",
        "kind": "servicenow",
        "base_url": MOCK,
        "username": "smoke-admin",
        "credential": "smoke-pass",
        "table": "incident",
        "enabled": True,
        "sync_on_create": True,
    },
)
check.ok("POST /api/integrations/itsm", status == 201 and itsm.get("id"), f"id={itsm.get('id')}")
itsm_id = itsm["id"]
status, test_result = request("POST", f"/api/integrations/itsm/{itsm_id}/test")
check.ok("ITSM test connection against the mock", status == 200 and test_result.get("ok") is True)

# ---------------------------------------------------------------- 7. seed a reviewable directory
status, source = request(
    "POST",
    "/api/sources",
    {
        "name": f"Q smoke HR feed {RUN}",
        "description": "Created by live_integrations_smoke.py",
        "source_type": "delimited_file",
        "is_authoritative": True,
        "connector_config": SOURCE_CONFIG,
        "correlation_config": [
            {"account_attr": "email", "identity_attr": "email", "ignore_case": True}
        ],
        "sync_interval_minutes": None,
        "delete_guard_percent": 10,
    },
)
check.ok("POST /api/sources", status == 201 and source.get("id"), f"id={source.get('id')}")
source_id = source["id"]
files = {"file": ("employees.csv", CSV_CONTENT.encode("utf-8"), "text/csv")}
status, upload = request("POST", f"/api/sources/{source_id}/upload", files=files)
check.ok(
    "POST /api/sources/{id}/upload",
    status == 202 and upload.get("status") == "success",
    str(upload.get("stats"))[:90],
)

status, identities = request("GET", "/api/identities?limit=200")
by_email = {row["email"]: row for row in identities["items"]}
check.ok(
    "identities created from the authoritative source",
    len(by_email) >= 5,
    f"total={identities['total']}",
)
alice_id = by_email["alice@example.com"]["id"]
bob_id = by_email["bob@example.com"]["id"]

# ---------------------------------------------------------------- 7. campaign → revoke → task
status, campaign = request(
    "POST",
    "/api/campaigns",
    {
        "name": f"Q smoke certification {RUN}",
        "description": "Created by live_integrations_smoke.py",
        "reviewer_identity_id": alice_id,
        "due_at": (datetime.now(UTC) + timedelta(days=14)).isoformat(),
        "scope": {"all_sources": True},
    },
)
check.ok("POST /api/campaigns", status == 201 and campaign.get("id"), f"id={campaign.get('id')}")
campaign_id = campaign["id"]
request("POST", f"/api/campaigns/{campaign_id}/generate")
status, campaign = request("POST", f"/api/campaigns/{campaign_id}/start")
check.ok("campaign started", status == 200 and campaign.get("status") == "active")

status, queue = request("GET", f"/api/reviews/queue?campaign_id={campaign_id}&limit=500")
bob_items = [row["item"] for row in queue["items"] if row["item"]["identity_id"] == bob_id]
check.ok("Bob has review items in the queue", len(bob_items) >= 1, f"items={len(bob_items)}")
status, _ = request(
    "POST",
    f"/api/campaigns/{campaign_id}/items/{bob_items[0]['id']}/decide",
    {"decision": "revoked", "comment": "Phase Q smoke revocation"},
)
check.ok("admin decides Bob's item: revoke", status == 200)

status, tasks = request("GET", "/api/remediation?limit=100")
open_tasks = [
    row for row in tasks["items"] if row["identity_id"] == bob_id and row["status"] == "open"
]
check.ok("the revoke opened a remediation task", len(open_tasks) >= 1, f"open={len(open_tasks)}")
task_id = open_tasks[0]["id"]

# ---------------------------------------------------------------- 9. ITSM sync (task push)
status, pump_stats = request("POST", "/api/integrations/itsm/pump")
check.ok(
    "the ITSM pump pushed the queued create",
    status == 200 and pump_stats.get("done", 0) >= 1,
    str(pump_stats),
)
status, task = request("GET", f"/api/remediation/{task_id}")
check.ok(
    "the task carries the external reference",
    bool(task.get("external_ref")),
    f"ref={task.get('external_ref')}",
)
check.ok(
    "the external URL points at the mock incident",
    ".do?sys_id=" in (task.get("external_url") or ""),
    str(task.get("external_url")),
)
summary = mock_get("/admin/summary")
incident = (summary.get("incidents") or {}).get(task["external_ref"]) or {}
check.ok(
    "the incident's correlation_id names the SIA task",
    incident.get("correlation_id") == f"sia-task-{task_id}",
    f"correlation_id={incident.get('correlation_id')}",
)

status, task = request("POST", f"/api/remediation/{task_id}/external-sync")
check.ok(
    "external-sync pulls the remote status (visibility only)",
    status == 200 and task.get("external_status") == "In Progress",
    f"status={task.get('external_status')}",
)

status, task = request(
    "POST", f"/api/remediation/{task_id}/done", {"note": "Phase Q smoke: access removed"}
)
check.ok("the technician marks the task done", status == 200 and task.get("status") == "done")
status, pump_stats = request("POST", "/api/integrations/itsm/pump")
check.ok(
    "the pump closed the remote incident",
    status == 200 and pump_stats.get("done", 0) >= 1,
    str(pump_stats),
)
incident = (mock_get("/admin/summary").get("incidents") or {}).get(task.get("external_ref")) or {}
check.ok(
    "the mock incident is closed (state 7)",
    incident.get("state") == "7",
    f"state={incident.get('state')}",
)

# ---------------------------------------------------------------- 9. ingestion (Okta from the mock)
status, connector = request(
    "POST",
    "/api/integrations/ingestion",
    {
        "name": f"Mock Okta {RUN}",
        "kind": "okta",
        "enabled": True,
        "config": {"domain": MOCK},
        "credential": {"token": "mock-ssws"},
        "interval_minutes": 5,
    },
)
check.ok("POST /api/integrations/ingestion (okta)", status == 201 and connector.get("id"))
connector_id = connector["id"]
status, pull = request("POST", f"/api/integrations/ingestion/{connector_id}/pull")
check.ok(
    "the first pull ingests the mock event",
    status == 200 and pull.get("fetched") == 1 and pull.get("inserted") == 1,
    str(pull),
)
status, pull = request("POST", f"/api/integrations/ingestion/{connector_id}/pull")
check.ok("the second pull is deduped", status == 200 and pull.get("duplicates") == 1, str(pull))
status, ingested = request("GET", "/api/integrations/ingestion/events?limit=20")
row = next((item for item in ingested["items"] if item["connector_id"] == connector_id), None)
check.ok(
    "the ingested event is browsable", row is not None and row.get("actor") == "alice@example.com"
)
check.ok(
    "the actor correlated to the seeded identity",
    row is not None and row.get("identity_id") == alice_id,
    f"identity_id={None if row is None else row.get('identity_id')}",
)

status, bad_connector = request(
    "POST",
    "/api/integrations/ingestion",
    {
        "name": f"Bad Okta {RUN}",
        "kind": "okta",
        "config": {"domain": MOCK},
        "credential": {"token": "wrong-token"},
        "interval_minutes": 5,
    },
)
status, pull = request("POST", f"/api/integrations/ingestion/{bad_connector['id']}/pull")
check.ok(
    "a rejected token surfaces as a pull error",
    status == 200 and bool(pull.get("error")),
    str(pull.get("error"))[:80],
)
request("DELETE", f"/api/integrations/ingestion/{bad_connector['id']}")

# ---------------------------------------------------------------- 10. launch links
status, link = request(
    "POST",
    "/api/launch-links",
    {
        "name": f"Incident runbook {RUN}",
        "url": "https://runbook.example.com/q-smoke",
        "description": "Phase Q smoke",
    },
)
check.ok("POST /api/launch-links", status == 201 and link.get("id"), f"id={link.get('id')}")
status, launch = request("POST", f"/api/launch-links/{link['id']}/launch")
check.ok(
    "the launch is recorded and returns the URL",
    status == 200 and launch.get("url", "").startswith("https://runbook"),
)
status, launches = request("GET", f"/api/launch-links/{link['id']}/launches")
check.ok("the launch evidence list has the entry", status == 200 and launches.get("total") == 1)
status, links = request("GET", "/api/launch-links")
check.ok("the link counter incremented", links["items"][0].get("launch_count") == 1)

# ---------------------------------------------------------------- 11. config export / import
status, envelope = request("GET", "/api/config/export")
text = json.dumps(envelope)
check.ok("the envelope is versioned", envelope.get("schema_version") == 1)
check.ok(
    "webhook and ITSM sections are exported",
    "webhooks" in envelope["data"] and "itsm_configs" in envelope["data"],
)
check.ok("secrets are never exported", "hook-secret" not in text and "smoke-pass" not in text)
status, report = request(
    "POST",
    "/api/config/import",
    {"schema_version": 1, "data": envelope["data"], "dry_run": True, "overwrite": False},
)
check.ok(
    "a dry-run import reports skips for existing rows",
    status == 200 and report.get("dry_run") is True and report.get("skipped", 0) >= 1,
    str(report.get("totals")),
)

print(f"\nAll {check.passed} integrations smoke checks passed.")
