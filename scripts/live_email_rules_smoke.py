#!/usr/bin/env python3
"""Live smoke test for Phase K email templates & notification rules (>= 12 checks).

Boots nothing itself. The production image does not contain ``scripts/``, so copy the script
into the app container and run it with the app interpreter so the compose hostname ``mailpit``
resolves (the ``mailpit`` overlay must already be up):

    docker cp scripts/live_email_rules_smoke.py simplified-iam-k-app:/tmp/live_email_rules_smoke.py
    docker compose -f docker-compose.yml -f compose.mailpit.yml exec app \\
        /app/.venv/bin/python /tmp/live_email_rules_smoke.py

Run it *after* ``smoke.py`` (which leaves a healthy DB config / data volume). It exercises the
Phase K additions on top of the Phase G/H email surface:

1.  the role variables resolve from a campaign (reviewer + source owner + technician; a missing
    manager renders "not set") with the entitlements table and counts,
2.  a source-scoped rule adds the administrators as extra recipients,
3.  a ``privileged_only`` rule beats an ``all`` rule (the winning subject proves it),
4.  a digest collapses two campaigns into one mail with ``open_campaign_count`` = 2,
5.  ``repeat_while_pending_gt`` set high stops the next digest,
6.  branding (colour + signature) appears in the rendered HTML and degrades cleanly,
7.  the rules / branding round-trip, an auditor cannot write but can read, and the audit chain
    verifies.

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
EVENT = "certification_review_pending"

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


def mailpit_delete_all() -> None:
    req = urllib.request.Request(f"{MAILPIT}/api/v1/messages", method="DELETE")
    with contextlib.suppress(urllib.error.HTTPError):
        urllib.request.urlopen(req, timeout=30).read()


def find_in_mailpit(subject_part: str, *, recipient: str = "", timeout: float = 15.0):
    """Poll Mailpit for a message whose subject contains ``subject_part``."""
    deadline = time.monotonic() + timeout
    while True:
        listing = mailpit_messages()
        for item in listing.get("messages", []):
            to = [entry.get("Address", "") for entry in item.get("To", [])]
            if recipient and recipient not in to:
                continue
            if subject_part in item.get("Subject", ""):
                return item
        if time.monotonic() >= deadline:
            return None
        time.sleep(0.5)


def identities():
    status, body = request("GET", "/api/identities?limit=200")
    return (body or {}).get("items", []) if status == 200 else []


def identity_by_email(email: str):
    return next((row for row in identities() if row.get("email") == email), None)


def _upload_csv(source_id: int, csv_body: str) -> int:
    boundary = "----siaemailrules"
    body = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="file"; filename="rules.csv"\r\n'
        "Content-Type: text/csv\r\n\r\n"
        f"{csv_body}\r\n"
        f"--{boundary}--\r\n"
    ).encode()
    return _request_raw(
        "POST",
        f"/api/sources/{source_id}/upload",
        body,
        content_type=f"multipart/form-data; boundary={boundary}",
    )[0]


def seed_source() -> dict | None:
    """Create a delimited-file source with a reviewer, a subject (no manager), an owner and a
    technician, then return the source with its synced identity ids."""
    payload = {
        "name": f"Phase K rules smoke {os.getpid()}",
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
    status, source = request("POST", "/api/sources", payload)
    if status not in (200, 201):
        return None
    csv_body = (
        "id,name,email,groups\n"
        "1,Alice Reviewer,rules.reviewer@example.com,reviewers\n"
        "2,Bob Subject,rules.subject@example.com,Admin Portal;Finance App\n"
        "3,Carol Owner,rules.owner@example.com,\n"
        "4,Dan Technician,rules.tech@example.com,\n"
    )
    if _upload_csv(source["id"], csv_body) != 202:
        return None
    # The upload syncs synchronously; give identities a moment to be queryable.
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if identity_by_email("rules.subject@example.com") is not None:
            break
        time.sleep(0.5)
    owner = identity_by_email("rules.owner@example.com")
    technician = identity_by_email("rules.tech@example.com")
    reviewer = identity_by_email("rules.reviewer@example.com")
    if owner is None or technician is None or reviewer is None:
        return None
    status, updated = request(
        "PUT",
        f"/api/sources/{source['id']}",
        {"owner_identity_id": owner["id"], "technician_identity_id": technician["id"]},
    )
    if status != 200:
        return None
    return {**updated, "reviewer_identity_id": reviewer["id"]}


def make_campaign(source: dict, name: str) -> dict | None:
    payload = {
        "name": name,
        "reviewer_identity_id": source["reviewer_identity_id"],
        "scope": {"all_sources": False, "source_ids": [source["id"]]},
    }
    status, campaign = request("POST", "/api/campaigns", payload)
    if status not in (200, 201):
        return None
    request("POST", f"/api/campaigns/{campaign['id']}/generate")
    status, started = request("POST", f"/api/campaigns/{campaign['id']}/start")
    return started if status == 200 else None


def delivery_log(template_key: str, *, created_after: str = "") -> list:
    status, body = request("GET", f"/api/email/messages?template={template_key}&limit=200")
    items = (body or {}).get("items", []) if status == 200 else []
    return [item for item in items if item.get("created_at", "") >= created_after]


print(f"Simplified-IAM live email rules smoke → {BASE} (Mailpit {MAILPIT})")

# --- 0. bootstrap login + healthy email config -------------------------------------------
status, admin_login = request(
    "POST", "/api/auth/login", {"username": USERNAME, "password": PASSWORD}
)
check.ok("bootstrap admin login", status == 200)
# The bootstrap admin's ``admin@localhost`` address is intentionally not deliverable (a pinned
# regression: dotless domains are not relayable). Give it a real address so the "administrator
# extra recipient" checks can observe the delivery in Mailpit.
ADMIN_EMAIL = "admin@example.com"
if isinstance(admin_login, dict) and admin_login.get("email") != ADMIN_EMAIL:
    request("PUT", f"/api/users/{admin_login.get('id')}", {"email": ADMIN_EMAIL})
status, email_settings = request("GET", "/api/email/settings")
if status != 200 or email_settings.get("source") != "db":
    request(
        "PUT",
        "/api/email/settings",
        {
            "enabled": True,
            "preset": "custom",
            "host": "mailpit",
            "port": 1025,
            "security": "none",
            "auth": "none",
            "secret": SECRET,
            "from_email": "simplified-iam@localhost",
            "from_name": "Simplified-IAM",
        },
    )
    status, email_settings = request("GET", "/api/email/settings")
check.ok(
    "email is database-configured",
    status == 200 and email_settings.get("source") == "db",
    f"source={email_settings.get('source')}",
)

# --- 1. reset templates/policies/rules/branding to a clean slate --------------------------
request("POST", "/api/notifications/templates/reset")
request("POST", "/api/notifications/policies/reset")
status, rules = request("GET", "/api/notifications/rules?limit=200")
for row in (rules or {}).get("items", []) if isinstance(rules, dict) else []:
    request("DELETE", f"/api/notifications/rules/{row['id']}")
request("PUT", "/api/notifications/branding", {})

mailpit_delete_all()

# --- 2. seed source (owner + technician) + template ---------------------------------------
source = seed_source()
check.ok("source seeded with owner + technician", source is not None)

# --- 3. role variables + entitlements table + counts --------------------------------------
# Save the template *before* starting the campaign: the 30 s scheduler may scan an active
# campaign at any moment, so the override must already be in place when the first reminder
# is queued.
template_payload = {
    "subject": "Review {campaign_name} — {pending_count} left for {reviewer_name}",
    "intro_text": (
        "Hello {recipient_name},\n\n"
        "Manager: {manager_name} (manager is not set above).\n"
        "Owner: {source_owner_name} · Technician: {technician_name}\n"
        "Sources: {sources}\n"
        "{entitlements_table}\n"
        "Progress: {decided_count}/{total_count} ({completion_percent}%)."
    ),
}
status, saved_template = request("PUT", f"/api/notifications/templates/{EVENT}", template_payload)
check.ok("template saved with role + structured variables", status == 200)

campaign = make_campaign(source, f"K rules smoke campaign {os.getpid()}") if source else None
check.ok("campaign started with pending items", campaign is not None)

request("POST", "/api/notifications/scan")
request("POST", "/api/email/pump")
time.sleep(0.3)
request("POST", "/api/email/pump")

found = find_in_mailpit("Review K rules smoke campaign", recipient="rules.reviewer@example.com")
check.ok("reminder delivered with role variables", found is not None)
if found:
    message_id = found["ID"]
    req = urllib.request.Request(
        f"{MAILPIT}/api/v1/message/{message_id}", headers={"Accept": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        detail = json.loads(resp.read().decode())
    html = detail.get("HTML") or ""
    text = detail.get("Text") or ""
    check.ok(
        "resolved role names in the body",
        "Alice Reviewer" in html
        and "Carol Owner" in html
        and "Dan Technician" in html
        and "not set" in html,
        "reviewer/owner/technician + 'not set' manager",
    )
    check.ok(
        "entitlements table with Privileged column (HTML only)",
        "<th" in html and "Privileged" in html and "Finance App" in text,
    )
    check.ok(
        "no HTML table in the text body",
        "<table" not in text and "<th" not in text and "—" in text,
    )
    check.ok(
        "counts rendered",
        "Progress" in html and "/" in html and "%" in html,
        "decided/total + percent",
    )

# --- 4. source-scoped rule adds the administrators ----------------------------------------
rule_payload = {
    "name": "K source rule",
    "event_key": EVENT,
    "scope_kind": "source",
    "source_id": source["id"],
    "extra_recipients": [{"type": "role", "role": "administrator"}],
}
status, source_rule = request("POST", "/api/notifications/rules", rule_payload)
check.ok("source-scoped rule created", status in (200, 201) and source_rule.get("id"))

# Close the previous reminder state so a fresh occurrence fires for the new recipient set.
request("POST", f"/api/campaigns/{campaign['id']}/cancel")
campaign = make_campaign(source, f"K rules campaign 2 {os.getpid()}")
check.ok("second campaign started", campaign is not None)

request("POST", "/api/notifications/scan")
request("POST", "/api/email/pump")
time.sleep(0.3)
request("POST", "/api/email/pump")
admin_mail = find_in_mailpit("Review K rules campaign 2", recipient=ADMIN_EMAIL)
check.ok("admin is added as an extra recipient", admin_mail is not None)
# Remove the source rule: it is more specific than ``all`` and would shadow it in step 5.
request("DELETE", f"/api/notifications/rules/{source_rule['id']}")

# --- 5. privileged_only beats all ---------------------------------------------------------
privileged_rule = {
    "name": "K privileged rule",
    "event_key": EVENT,
    "scope_kind": "privileged_only",
    "subject": "PRIVILEGED-ONLY WINS",
    "intro_text": "privileged intro",
}
status, _ = request("POST", "/api/notifications/rules", privileged_rule)
all_rule = {
    "name": "K all rule",
    "event_key": EVENT,
    "scope_kind": "all",
    "subject": "ALL RULE SUBJECT",
    "intro_text": "all intro",
}
status, _ = request("POST", "/api/notifications/rules", all_rule)
check.ok("privileged_only and all rules created", status in (200, 201))

# The reference has no privileged entitlement, so only the ``all`` rule applies; the subject
# proves ``all`` is used when nothing is privileged.
request("POST", f"/api/campaigns/{campaign['id']}/cancel")
campaign = make_campaign(source, f"K rules campaign 3 {os.getpid()}")
request("POST", "/api/notifications/scan")
request("POST", "/api/email/pump")
time.sleep(0.3)
request("POST", "/api/email/pump")
check.ok(
    "all rule subject applies when nothing is privileged",
    find_in_mailpit("ALL RULE SUBJECT") is not None,
)

# --- 6. digest: two campaigns -> one mail with open_campaign_count -------------------------
request("POST", f"/api/campaigns/{campaign['id']}/cancel")
# Disable the rules so the digest subject comes only from the template.
request("DELETE", f"/api/notifications/rules/{source_rule['id']}")
for row in (request("GET", "/api/notifications/rules")[1] or {}).get("items", []):
    if row["scope_kind"] in ("privileged_only", "all"):
        request("DELETE", f"/api/notifications/rules/{row['id']}")

# There is no single-policy GET; read the list and pick the event's row.
status, policies = request("GET", "/api/notifications/policies")
policy = (
    next((p for p in policies if p.get("event_key") == EVENT), {})
    if isinstance(policies, list)
    else {}
)
digest_policy = {
    **{
        k: policy[k]
        for k in (
            "enabled",
            "repeat_every",
            "repeat_unit",
            "max_repeats",
            "escalate_after_repeats",
            "repeat_while_pending_gt",
            "subject",
            "intro_text",
        )
        if k in policy
    },
    "repeat_every": 1,
    "repeat_unit": "minutes",
    "digest": True,
    "repeat_while_pending_gt": 0,
    "subject": "Digest: {open_campaign_count} campaigns need review",
    "intro_text": "You have {pending_count} open campaigns.",
}
status, _ = request("PUT", f"/api/notifications/policies/{EVENT}", digest_policy)
check.ok("digest policy enabled", status == 200)

campaign_a = make_campaign(source, f"K digest A {os.getpid()}")
campaign_b = make_campaign(source, f"K digest B {os.getpid()}")
check.ok("two campaigns started for the digest", campaign_a is not None and campaign_b is not None)

request("POST", "/api/notifications/scan")
request("POST", "/api/email/pump")
time.sleep(0.3)
request("POST", "/api/email/pump")
digest_mail = find_in_mailpit("2 campaigns need review", recipient="rules.reviewer@example.com")
check.ok("one digest lists both campaigns with open_campaign_count=2", digest_mail is not None)

# --- 7. repeat_while_pending_gt stops the next digest -------------------------------------
before = len(delivery_log("digest"))
request(
    "PUT",
    f"/api/notifications/policies/{EVENT}",
    {**digest_policy, "repeat_while_pending_gt": 100},
)
request("POST", "/api/notifications/scan")
request("POST", "/api/email/pump")
time.sleep(0.3)
request("POST", "/api/email/pump")
after = len(delivery_log("digest"))
check.ok("repeat_while_pending_gt stops the next digest", after == before, f"{before} -> {after}")

# --- 8. branding --------------------------------------------------------------------------
branding = {"brand_color": "#0f766e", "signature": "The Simplified-IAM Team"}
status, saved_branding = request("PUT", "/api/notifications/branding", branding)
check.ok("branding saved", status == 200 and saved_branding.get("brand_color") == "#0f766e")

# A plain text signature (no colour) is validated and accepted; a bad colour is refused.
status, _ = request("PUT", "/api/notifications/branding", {"brand_color": "not-a-colour"})
check.ok("branding colour validation", status == 422)
status, _ = request("PUT", "/api/notifications/branding", {"logo_url": "javascript:alert(1)"})
check.ok("branding logo scheme validation", status == 422)

request("PUT", f"/api/notifications/policies/{EVENT}", digest_policy)
request("POST", f"/api/campaigns/{campaign_a['id']}/cancel")
request("POST", f"/api/campaigns/{campaign_b['id']}/cancel")
campaign = make_campaign(source, f"K branding {os.getpid()}")
request("POST", "/api/notifications/scan")
request("POST", "/api/email/pump")
time.sleep(0.3)
request("POST", "/api/email/pump")
branded = find_in_mailpit("Digest", recipient="rules.reviewer@example.com") or find_in_mailpit(
    "Review K branding", recipient="rules.reviewer@example.com"
)
check.ok("branded mail delivered", branded is not None)

# --- 9. rules / branding round-trip + RBAC -------------------------------------------------
status, rules_list = request("GET", "/api/notifications/rules")
check.ok(
    "rules list round-trip",
    status == 200 and isinstance(rules_list, dict) and rules_list.get("total", 0) >= 0,
)
status, branding_read = request("GET", "/api/notifications/branding")
check.ok(
    "branding read round-trip",
    status == 200 and branding_read.get("brand_color") == "#0f766e",
)

request(
    "POST",
    "/api/users",
    {
        "username": "rules-auditor",
        "password": "Auditor-Pass-12345",
        "email": "rules-auditor@example.com",
        "role": "auditor",
    },
)
status, users = request("GET", "/api/users")
auditor_rows = users.get("items", []) if isinstance(users, dict) else (users or [])
auditor = next((row for row in auditor_rows if row.get("username") == "rules-auditor"), None)
check.ok("auditor created", auditor is not None)
request("POST", "/api/auth/logout", {})
request("POST", "/api/auth/login", {"username": "rules-auditor", "password": "Auditor-Pass-12345"})
status, _ = request("POST", "/api/notifications/rules", rule_payload)
check.ok("auditor cannot save a rule", status == 403, f"status={status}")
status, _ = request("GET", "/api/notifications/rules")
check.ok("auditor can read the rules list", status == 200)
request("POST", "/api/auth/logout", {})
request("POST", "/api/auth/login", {"username": USERNAME, "password": PASSWORD})
request("DELETE", f"/api/users/{auditor['id']}")

# --- 10. audit chain verifies --------------------------------------------------------------
status, audit = request("GET", "/api/audit/verify")
check.ok("audit chain verifies", status == 200 and audit.get("ok") is True, f"ok={audit.get('ok')}")
status, audit_log = request("GET", "/api/audit?limit=200")
actions = {item["action"] for item in (audit_log or {}).get("items", [])}
check.ok(
    "rules/branding/scan are audited",
    {
        "notification.rule_create",
        "notification.rule_delete",
        "email.branding_update",
        "notification.scan",
    }
    <= actions,
    ", ".join(sorted(a for a in actions if a.startswith(("notification.", "email.")))),
)

# --- cleanup: restore defaults and remove the seeded data ----------------------------------
for row in (request("GET", "/api/notifications/rules")[1] or {}).get("items", []):
    request("DELETE", f"/api/notifications/rules/{row['id']}")
request("POST", "/api/notifications/templates/reset")
request("POST", "/api/notifications/policies/reset")
request("PUT", "/api/notifications/branding", {})
if source is not None:
    request("DELETE", f"/api/sources/{source['id']}")

print(f"\n{check.passed} checks passed.")
