#!/usr/bin/env python3
"""Live smoke test for Phase J governance automation and scheduled reports.

Runs against a live Simplified-IAM stack that already has a bootstrapped ``admin``/``admin``
(the ``scripts/smoke.py`` run) and a reachable email sink for the assertions below (that
sink is pending conversion - the Mailpit overlay was removed). Run it inside the app container
with the app interpreter (the production image ships no ``scripts/``):

    docker cp scripts/live_automation_smoke.py <app>:/tmp/
    docker exec <app> /app/.venv/bin/python /tmp/live_automation_smoke.py http://127.0.0.1:8095

The smoke seeds its own file source (``scripts/smoke.py`` deletes its source on the way out),
then exercises: campaign templates (fixed + manager reviewers, recurrence, idempotent runs), the
due-date auto-approve, the scheduler health endpoint, the report registry + CSV download, a
scheduled report run and its mail delivery, and the audit chain.

Environment:
    SIA_SMOKE_USERNAME / SIA_SMOKE_PASSWORD   admin credentials (default admin/admin)
    SIA_MAILPIT_URL                           default http://mailpit:8025
"""
# PENDING MOCK REMOVAL: this script still asserts email delivery via the local Mailpit sink,
# which was removed with the email mock (see CHANGELOG, Unreleased). Convert its assertions to
# dev_sink=outbox_only (or the real inbox) when this feature's real email path is confirmed.

from __future__ import annotations

import contextlib
import http.cookiejar
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:8095"
MAILPIT = os.environ.get("SIA_MAILPIT_URL", "http://mailpit:8025").rstrip("/")
USERNAME = os.environ.get("SIA_SMOKE_USERNAME", "admin")
PASSWORD = os.environ.get("SIA_SMOKE_PASSWORD", "admin")

SAMPLE = Path(__file__).resolve().parent.parent / "sample-data" / "employees.csv"
RUN = datetime.now(UTC).strftime("%H%M%S")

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


def request(method: str, path: str, body=None, raw_text: bool = False):
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
    try:
        with opener.open(req, timeout=90) as resp:
            text = resp.read().decode()
            if raw_text:
                return resp.status, text
            return resp.status, (json.loads(text) if text else None)
    except urllib.error.HTTPError as exc:
        text = exc.read().decode()
        if raw_text:
            return exc.code, text
        try:
            return exc.code, (json.loads(text) if text else None)
        except json.JSONDecodeError:
            return exc.code, text


def _raw(method: str, path: str, body: bytes, *, content_type: str):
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
        f"{MAILPIT}/api/v1/messages?limit=100", headers={"Accept": "application/json"}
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


def find_in_mailpit(recipient: str, subject_part: str, timeout: float = 20.0):
    deadline = time.monotonic() + timeout
    while True:
        listing = mailpit_messages()
        for item in listing.get("messages", []):
            to = [entry.get("Address", "") for entry in item.get("To", [])]
            if (not recipient or recipient in to) and subject_part in item.get("Subject", ""):
                return item
        if time.monotonic() >= deadline:
            return None
        time.sleep(0.5)


def wait_for(predicate, timeout: float, *, label: str):
    """Poll ``predicate()`` until it returns a truthy value or the deadline passes."""
    deadline = time.monotonic() + timeout
    while True:
        value = predicate()
        if value:
            return value
        if time.monotonic() >= deadline:
            raise SystemExit(f"  TIMEOUT waiting for {label}")
        time.sleep(1.0)


def iso(dt: datetime) -> str:
    """Naive-UTC ISO string, matching the app's SQLite datetime convention."""
    return dt.astimezone(UTC).replace(tzinfo=None).isoformat()


def now_naive() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def find_identity(rows: list[dict], email: str) -> dict | None:
    for row in rows:
        if row.get("email") == email or row.get("username") == email:
            return row
    return None


def seed_source() -> tuple[list[dict], int]:
    """Upload ``employees.csv`` into a fresh authoritative source; return the identity list."""
    payload = {
        "name": f"Phase J automation smoke {RUN}",
        "description": "Created by scripts/live_automation_smoke.py",
        "source_type": "delimited_file",
        "is_authoritative": True,
        "connector_config": {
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
        },
        "correlation_config": [
            {"account_attr": "email", "identity_attr": "email", "ignore_case": True}
        ],
        "sync_interval_minutes": None,
        "delete_guard_percent": 10,
    }
    status, source = request("POST", "/api/sources", payload)
    check.ok(
        "seed source created",
        status == 201 and bool(source.get("id")),
        f"id={source.get('id')}",
    )
    source_id = source["id"]

    boundary = "----siajsmoke"
    body = (
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="employees.csv"\r\n'
            "Content-Type: text/csv\r\n\r\n"
        ).encode()
        + SAMPLE.read_bytes()
        + f"\r\n--{boundary}--\r\n".encode()
    )
    status, upload = _raw(
        "POST",
        f"/api/sources/{source_id}/upload",
        body,
        content_type=f"multipart/form-data; boundary={boundary}",
    )
    check.ok(
        "seed source uploaded",
        status == 202 and upload.get("status") == "success",
        f"status={upload.get('status')}",
    )
    status, identities = request("GET", "/api/identities?limit=200")
    rows = identities.get("items", []) if status == 200 else []
    check.ok("seed identities present", len(rows) >= 20, f"{len(rows)} identities")
    return rows, source_id


def poll_campaign(campaign_id: int, *, status_want: str, timeout: float = 120.0) -> dict:
    """Poll a campaign until it reaches ``status_want`` (or the deadline)."""
    deadline = time.monotonic() + timeout
    while True:
        status, campaign = request("GET", f"/api/campaigns/{campaign_id}")
        if status == 200 and campaign.get("status") == status_want:
            return campaign
        if time.monotonic() >= deadline:
            raise SystemExit(
                f"  TIMEOUT waiting for campaign {campaign_id} -> {status_want} "
                f"(now {campaign.get('status') if isinstance(campaign, dict) else campaign})"
            )
        time.sleep(2.0)


print(f"Simplified-IAM live automation smoke → {BASE} (Mailpit {MAILPIT})")

# 1. Baseline and login
status, health = request("GET", "/api/health")
check.ok(
    "GET /api/health",
    status == 200 and health.get("status") == "ok",
    f"v{health.get('version')}",
)
status, me = request("POST", "/api/auth/login", {"username": USERNAME, "password": PASSWORD})
check.ok("login", status == 200 and me.get("role") == "admin", f"role={me.get('role')}")
mailpit_delete_all()

# 2. Seed reviewable data
identities, source_id = seed_source()
alice = find_identity(identities, "alice@example.com")
karen = find_identity(identities, "karen@example.com")
check.ok("Alice identity found", alice is not None, f"id={alice.get('id') if alice else None}")
check.ok("Karen identity found", karen is not None, f"id={karen.get('id') if karen else None}")
alice_id = alice["id"]
karen_id = karen["id"]

# 3. Campaign template list
status, templates = request("GET", "/api/campaign-templates")
check.ok("GET /api/campaign-templates", status == 200 and isinstance(templates.get("items"), list))

# 4. Fixed-reviewer template with monthly recurrence
status, template = request(
    "POST",
    "/api/campaign-templates",
    {
        "name": f"Quarterly review {RUN}",
        "description": "Fixed reviewer, monthly recurrence",
        "scope": {"all_sources": True},
        "reviewer_mode": "fixed",
        "reviewer_identity_id": alice_id,
        "due_in_days": 14,
        "on_due": "auto_approve",
        "recurrence": "monthly",
        "recurrence_day": 1,
        "start_enabled": True,
        "is_active": True,
    },
)
check.ok("create fixed-reviewer template", status == 201, f"id={template.get('id')}")
template_id = template["id"]
next_run = template.get("next_run_at")
check.ok(
    "recurrence computed next_run_at",
    bool(next_run) and datetime.fromisoformat(next_run) > now_naive(),
    f"next={next_run}",
)

# 5. Run now -> one active campaign for Alice
status, run = request("POST", f"/api/campaign-templates/{template_id}/run")
check.ok(
    "run now (fixed)",
    status == 200 and run.get("status") == "completed",
    f"run={run.get('id')} campaigns={len(run.get('summary', {}).get('campaigns', []))}",
)
fixed_run_id = run["id"]
fixed_campaigns = run["summary"]["campaigns"]
check.ok("fixed run created one campaign", len(fixed_campaigns) == 1, f"{len(fixed_campaigns)}")
fixed_name = template["name"]

status, campaign_list = request("GET", "/api/campaigns?limit=200")
fixed_campaign = next((c for c in campaign_list["items"] if c["name"] == fixed_name), None)
check.ok(
    "fixed campaign is active with Alice as reviewer",
    fixed_campaign is not None
    and fixed_campaign["status"] == "active"
    and fixed_campaign.get("reviewer_name") == "Alice Anderson",
    f"status={fixed_campaign.get('status') if fixed_campaign else None} "
    f"reviewer={fixed_campaign.get('reviewer_name') if fixed_campaign else None}",
)
check.ok(
    "fixed campaign has items",
    bool(fixed_campaign and fixed_campaign["metrics"]["total"] > 0),
    f"items={fixed_campaign['metrics']['total'] if fixed_campaign else 0}",
)
fixed_campaign_id = fixed_campaign["id"]

# 6. Idempotent run now (same minute) -> same run, no second campaign
status, run2 = request("POST", f"/api/campaign-templates/{template_id}/run")
check.ok(
    "run now is idempotent per minute",
    status == 200 and run2.get("id") == fixed_run_id,
    f"run={run2.get('id')}",
)
status, campaign_list = request("GET", "/api/campaigns?limit=200")
same_name_count = sum(1 for c in campaign_list["items"] if c["name"] == fixed_name)
check.ok("no duplicate campaign", same_name_count == 1, f"{same_name_count}")

# 7. Manager template: one campaign per manager + a fallback campaign
status, mgr_template = request(
    "POST",
    "/api/campaign-templates",
    {
        "name": f"Manager review {RUN}",
        "description": "Each manager reviews their own team",
        "scope": {"all_sources": True},
        "reviewer_mode": "manager",
        "fallback_reviewer_identity_id": karen_id,
        "due_in_days": 7,
        "on_due": "none",
        "recurrence": "none",
        "start_enabled": True,
        "is_active": True,
    },
)
check.ok("create manager template", status == 201, f"id={mgr_template.get('id')}")
status, mgr_run = request("POST", f"/api/campaign-templates/{mgr_template['id']}/run")
check.ok("run now (manager)", status == 200 and mgr_run.get("status") == "completed")
mgr_campaigns = mgr_run["summary"]["campaigns"]
check.ok(
    "manager run created one campaign per manager",
    len(mgr_campaigns) >= 2,
    f"{len(mgr_campaigns)} campaigns",
)
check.ok(
    "fallback reviewer keeps the run free of skips",
    mgr_run["summary"].get("skipped_identities") == [],
    f"skipped={mgr_run['summary'].get('skipped_identities')}",
)
check.ok(
    "every manager campaign has review items",
    all(c.get("items", 0) > 0 for c in mgr_campaigns),
    ", ".join(f"{c['name']}:{c.get('items')}" for c in mgr_campaigns[:5]),
)

# 8. Scheduler health endpoint
status, scheduler = request("GET", "/api/settings/scheduler")
check.ok("GET /api/settings/scheduler", status == 200, f"enabled={scheduler.get('enabled')}")
job_names = {job["name"] for job in scheduler.get("jobs", [])}
expected_jobs = {
    "sync_due",
    "email_pump",
    "notification_scan",
    "templates_due",
    "reports_due",
    "cancel_stale_runs",
    "report_retention",
}
check.ok("scheduler lists every job", expected_jobs <= job_names, f"{len(job_names)} jobs")

# 9. Report registry + on-demand export + CSV download
status, registry = request("GET", "/api/reports")
check.ok(
    "GET /api/reports lists six built-ins",
    status == 200 and len(registry) == 6,
    f"{len(registry)} reports",
)
status, export = request("POST", "/api/reports/access_review_status/export")
check.ok(
    "on-demand export runs",
    status == 200 and export.get("status") == "completed" and export.get("file_size", 0) > 0,
    f"run={export.get('id')} rows={export.get('row_count')} bytes={export.get('file_size')}",
)
status, csv_text = request("GET", f"/api/reports/runs/{export['id']}/download", raw_text=True)
header = csv_text.splitlines()[0] if csv_text else ""
check.ok(
    "CSV download header matches the registry",
    status == 200 and header == "campaign,reviewer,due_at,items,decided,pending_percent",
    f"header={header!r}",
)

# 10. Scheduled report -> run now -> mail with a link
status, schedule = request(
    "POST",
    "/api/reports/schedules",
    {
        "report_key": "access_review_status",
        "name": f"Weekly access review {RUN}",
        "cadence": "daily",
        "time_of_day": "08:00",
        "recipient_user_ids": [],
        "extra_recipients": ["admin@example.com"],
        "is_active": True,
    },
)
check.ok("create scheduled report", status == 201, f"id={schedule.get('id')}")
schedule_id = schedule["id"]
status, sched_run = request("POST", f"/api/reports/schedules/{schedule_id}/run")
check.ok(
    "schedule run now",
    status == 200 and sched_run.get("status") == "completed",
    f"run={sched_run.get('id')} rows={sched_run.get('row_count')}",
)

# 11. Live due-date auto-approve (draft campaign edited overdue, then started)
status, auto_template = request(
    "POST",
    "/api/campaign-templates",
    {
        "name": f"Auto-approve {RUN}",
        "description": "Due-date auto-approve",
        "scope": {"all_sources": True},
        "reviewer_mode": "fixed",
        "reviewer_identity_id": alice_id,
        "due_in_days": 0,
        "on_due": "auto_approve",
        "recurrence": "none",
        "start_enabled": False,
        "is_active": True,
    },
)
check.ok("create auto-approve template", status == 201, f"id={auto_template.get('id')}")
status, auto_run = request("POST", f"/api/campaign-templates/{auto_template['id']}/run")
check.ok("auto-approve run leaves a draft", status == 200 and auto_run.get("status") == "completed")
auto_name = auto_template["name"]
status, campaign_list = request("GET", "/api/campaigns?limit=200")
auto_campaign = next((c for c in campaign_list["items"] if c["name"] == auto_name), None)
check.ok(
    "auto-approve campaign is a draft",
    auto_campaign is not None and auto_campaign["status"] == "draft",
    f"status={auto_campaign.get('status') if auto_campaign else None}",
)
auto_campaign_id = auto_campaign["id"]
past = datetime.now(UTC) - timedelta(days=1)
status, updated = request("PUT", f"/api/campaigns/{auto_campaign_id}", {"due_at": iso(past)})
check.ok("overdue due date set on the draft", status == 200)
status, started = request("POST", f"/api/campaigns/{auto_campaign_id}/start")
check.ok("overdue campaign starts", status == 200, f"status={started.get('status')}")
completed = poll_campaign(auto_campaign_id, status_want="completed", timeout=150.0)
check.ok(
    "auto-approve completed the campaign",
    completed["metrics"]["pending"] == 0 and completed["metrics"]["approved"] > 0,
    f"approved={completed['metrics']['approved']}",
)

# 12. Audit entries
status, audit = request(
    "GET",
    f"/api/audit?action=campaign.auto_approve&entity_type=campaign&entity_id={auto_campaign_id}&limit=10",
)
auto_entries = audit.get("items", [])
check.ok(
    "campaign.auto_approve audit written once",
    len(auto_entries) == 1 and auto_entries[0].get("actor") == "system:auto-approve",
    f"{len(auto_entries)} entry actor={auto_entries[0].get('actor') if auto_entries else None}",
)
status, verify = request("GET", "/api/audit/verify")
check.ok(
    "audit chain verifies",
    status == 200 and verify.get("ok") is True,
    f"checked={verify.get('checked')}",
)

# 13. The report mail landed in Mailpit with the download link
request("POST", "/api/email/pump")
mail = find_in_mailpit("admin@example.com", "Report ready")
check.ok(
    "report mail delivered to the recipient",
    mail is not None,
    f"subject={mail.get('Subject') if mail else None}",
)
check.ok(
    "report mail carries the app link",
    mail is not None
    and "/reports" in ((mailpit_message(mail["ID"]).get("Text", "")) if mail else ""),
    "link in text body",
)

print(f"\n{check.passed} checks passed")
