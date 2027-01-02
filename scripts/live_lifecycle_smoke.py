#!/usr/bin/env python3
"""Live smoke test for Phase L lifecycle events + bounded automation rules (>= 14 checks).

Boots nothing itself. The production image does not contain ``scripts/``, so copy the script
into the app container and run it with the app interpreter (email assertions are pending
conversion - the Mailpit overlay was removed; see the note below):

    docker cp scripts/live_lifecycle_smoke.py <app>:/tmp/live_lifecycle_smoke.py
    docker exec <app> /app/.venv/bin/python /tmp/live_lifecycle_smoke.py http://127.0.0.1:8095

Run it *after* ``smoke.py`` (which leaves a healthy DB config / data volume). It seeds its own
authoritative delimited-file source whose identity profile maps ``lifecycle_state <- status``,
then exercises:

1.  the first sync derives ``joiner`` and ``access_granted`` events,
2.  re-syncing the same file derives nothing new (idempotent),
3.  a changed file derives ``mover``, ``leaver`` and ``access_removed``,
4.  the seeded defaults fire (joiner/mover → review, leaver → remove) as remediation tasks,
5.  the dry-run preview reports matches without writing anything,
6.  a ``notify`` rule delivers the lifecycle_event mail to Mailpit,
7.  a ``mark`` rule changes the identity state and announces it,
8.  a cloned seeded default is a disabled draft that, once tuned + enabled, fires,
9.  RBAC blocks an auditor from saving or cloning a rule, and the audit chain verifies.

Every assertion prints; the first failure exits non-zero.

Environment:
    SIA_SMOKE_USERNAME / SIA_SMOKE_PASSWORD   admin credentials (default admin/admin)
    SIA_API_BASE                              default http://127.0.0.1:8095
    SIA_MAILPIT_URL                           default http://mailpit:8025
"""
# PENDING MOCK REMOVAL: this script still asserts email delivery via the local Mailpit sink,
# which was removed with the email mock (see CHANGELOG, Unreleased). Convert its assertions to
# dev_sink=outbox_only (or the real inbox) when this feature's real email path is confirmed.

from __future__ import annotations

import http.cookiejar
import json
import os
import sys
import time
import urllib.error
import urllib.request

BASE = os.environ.get("SIA_API_BASE", "http://127.0.0.1:8095").rstrip("/")
MAILPIT = os.environ.get("SIA_MAILPIT_URL", "http://mailpit:8025").rstrip("/")
USERNAME = os.environ.get("SIA_SMOKE_USERNAME", "admin")
PASSWORD = os.environ.get("SIA_SMOKE_PASSWORD", "admin")

if len(sys.argv) > 1:
    BASE = sys.argv[1].rstrip("/")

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
        with opener.open(req, timeout=120) as resp:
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
        with opener.open(req, timeout=120) as resp:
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


def find_in_mailpit(subject_part: str, *, timeout: float = 20.0):
    deadline = time.monotonic() + timeout
    while True:
        listing = mailpit_messages()
        for item in listing.get("messages", []):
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


def lifecycle_events(event_type: str | None = None, source_id: int | None = None):
    params = ["limit=200"]
    if event_type:
        params.append(f"event_type={event_type}")
    if source_id is not None:
        params.append(f"source_id={source_id}")
    status, body = request("GET", "/api/lifecycle/events?" + "&".join(params))
    return (body or {}).get("items", []) if status == 200 else []


def remediation_tasks():
    status, body = request("GET", "/api/remediation?limit=200")
    return (body or {}).get("items", []) if status == 200 else []


def user_by_username(username: str):
    status, body = request("GET", "/api/users")
    rows = body.get("items", []) if isinstance(body, dict) else (body or [])
    return next((row for row in rows if row.get("username") == username), None)


def _upload_csv(source_id: int, csv_body: str) -> int:
    boundary = "----sialifecycle"
    body = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="file"; filename="lifecycle.csv"\r\n'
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


CSV_V1 = (
    "id,name,email,department,groups,status\n"
    "1,Alice Active,life.alice@example.com,Engineering,admins,active\n"
    "2,Bob Leaving,life.bob@example.com,Sales,finance,active\n"
)
CSV_V2 = (
    "id,name,email,department,groups,status\n"
    "1,Alice Active,life.alice@example.com,Platform,admins,active\n"
    "2,Bob Leaving,life.bob@example.com,Sales,,terminated\n"
)
CSV_V3 = (
    "id,name,email,department,groups,status\n"
    "1,Alice Active,life.alice@example.com,Platform,admins,terminated\n"
    "2,Bob Leaving,life.bob@example.com,Sales,,terminated\n"
)

PROFILE_MAPPINGS = [
    {"identity_attr": "username", "source_attr": "email"},
    {"identity_attr": "email", "source_attr": "email"},
    {"identity_attr": "display_name", "source_attr": "name"},
    {"identity_attr": "department", "source_attr": "department"},
    {"identity_attr": "lifecycle_state", "source_attr": "status"},
]


def seed_source() -> dict | None:
    """Create an authoritative delimited source, apply a lifecycle profile, upload CSV v1."""
    payload = {
        "name": f"Phase L lifecycle smoke {os.getpid()}",
        "source_type": "delimited_file",
        "is_authoritative": True,
        "connector_config": {
            "delimiter": ",",
            "has_header": True,
            "multi_value_sep": ";",
            "columns": ["id", "name", "email", "department", "groups", "status"],
            "mapping": {
                "native_id": "id",
                "account_name": "name",
                "display_name": "name",
                "email": "email",
                "department": "department",
                "entitlements": ["groups"],
            },
        },
        "correlation_config": [{"account_attr": "email", "identity_attr": "email"}],
    }
    status, source = request("POST", "/api/sources", payload)
    if status not in (200, 201):
        return None
    source_id = source["id"]
    status, profiles = request("GET", "/api/identity-profiles?limit=200")
    profile_rows = profiles.get("items", []) if isinstance(profiles, dict) else (profiles or [])
    profile = next((row for row in profile_rows if row.get("source_id") == source_id), None)
    if profile is None:
        return None
    status, updated_profile = request(
        "PUT",
        f"/api/identity-profiles/{profile['id']}",
        {"attribute_mappings": PROFILE_MAPPINGS},
    )
    if status != 200:
        return None
    if _upload_csv(source_id, CSV_V1) != 202:
        return None
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        alice = identity_by_email("life.alice@example.com")
        bob = identity_by_email("life.bob@example.com")
        if alice is not None and bob is not None:
            break
        time.sleep(0.5)
    # Give the source an owner + technician so the task routing resolves to a real person.
    if alice is not None:
        request(
            "PUT",
            f"/api/sources/{source_id}",
            {"owner_identity_id": alice["id"], "technician_identity_id": alice["id"]},
        )
    return {**source, "profile_id": updated_profile["id"]}


print(f"Simplified-IAM live lifecycle smoke → {BASE} (Mailpit {MAILPIT})")

# --- 0. bootstrap login + deliverable admin address ---------------------------------------
status, admin_login = request(
    "POST", "/api/auth/login", {"username": USERNAME, "password": PASSWORD}
)
check.ok("bootstrap admin login", status == 200)
ADMIN_EMAIL = "admin@example.com"
if isinstance(admin_login, dict) and admin_login.get("email") != ADMIN_EMAIL:
    request("PUT", f"/api/users/{admin_login.get('id')}", {"email": ADMIN_EMAIL})

# --- 1. seed source + first sync derives joiner + access_granted --------------------------
source = seed_source()
check.ok("authoritative source seeded with lifecycle profile", source is not None)
assert source is not None
source_id = source["id"]

alice = identity_by_email("life.alice@example.com")
bob = identity_by_email("life.bob@example.com")
check.ok("both identities created", alice is not None and bob is not None)

joiners = lifecycle_events("joiner", source_id)
grants = lifecycle_events("access_granted", source_id)
check.ok("joiner events derived for both identities", len(joiners) == 2, f"{len(joiners)} joiners")
check.ok("access_granted events derived", len(grants) >= 2, f"{len(grants)} grants")

# --- 2. re-sync the same file derives nothing new (idempotent) ----------------------------
if _upload_csv(source_id, CSV_V1) != 202:
    check.ok("re-upload same CSV accepted", False)
check.ok(
    "re-sync derives no duplicate joiner events",
    len(lifecycle_events("joiner", source_id)) == 2,
)

# --- 3. changed file derives mover + leaver + access_removed ------------------------------
if _upload_csv(source_id, CSV_V2) != 202:
    check.ok("upload changed CSV accepted", False)
deadline = time.monotonic() + 30
while time.monotonic() < deadline:
    if lifecycle_events("leaver", source_id) and lifecycle_events("mover", source_id):
        break
    time.sleep(0.5)

movers = lifecycle_events("mover", source_id)
leavers = lifecycle_events("leaver", source_id)
removed = lifecycle_events("access_removed", source_id)
check.ok("mover event derived", len(movers) >= 1, f"{len(movers)} movers")
check.ok("leaver event derived", len(leavers) >= 1, f"{len(leavers)} leavers")
check.ok("access_removed event derived", len(removed) >= 1, f"{len(removed)} removed")

# --- 4. seeded defaults fire (joiner/mover -> review, leaver -> remove) -------------------
status, first_eval = request("POST", "/api/automation/evaluate")
check.ok(
    "seeded defaults fire for joiner + mover + leaver",
    status == 200 and first_eval.get("fired", 0) >= 4 and first_eval.get("errors") == 0,
    json.dumps(first_eval, default=str),
)

status, second_eval = request("POST", "/api/automation/evaluate")
check.ok(
    "re-evaluate fires nothing (fire-once ledger)",
    # The no-rule events (access_granted / access_removed) are left unprocessed, so they are
    # re-scanned and re-skipped; the already-fired events are not re-fired. Assert only the
    # fire-once invariant (fired == 0) and that every re-scanned event was skipped — never an
    # absolute count, since the volume may hold events from an earlier smoke run.
    status == 200
    and second_eval.get("fired") == 0
    and second_eval.get("skipped") == second_eval.get("scanned"),
    json.dumps(second_eval, default=str),
)

tasks = remediation_tasks()
review_tasks = [
    t
    for t in tasks
    if t.get("kind") == "review" and t.get("identity_id") in {alice["id"], bob["id"]}
]
remove_tasks = [t for t in tasks if t.get("kind") == "remove" and t.get("identity_id") == bob["id"]]
check.ok(
    "seeded defaults opened review + remove tasks",
    len(review_tasks) == 3 and len(remove_tasks) == 1,
    f"{len(review_tasks)} review, {len(remove_tasks)} remove",
)
leaver_task = remove_tasks[0] if remove_tasks else {}
check.ok(
    "leaver remove task targets the leaver with no entitlement",
    leaver_task.get("identity_id") == bob["id"] and leaver_task.get("entitlement_id") is None,
    f"identity={leaver_task.get('identity_id')} entitlement={leaver_task.get('entitlement_id')}",
)

# --- 5. dry-run preview reports matches without writing -----------------------------------
_, before_rules = request("GET", "/api/automation/rules?limit=200")
before_rule_count = (
    before_rules.get("total", 0) if isinstance(before_rules, dict) else len(before_rules or [])
)
status, dry = request(
    "POST",
    "/api/automation/rules/dry-run",
    {
        "name": "dry only",
        "event_type": "access_granted",
        "condition": "always",
        "condition_value": None,
        "action": "notify",
        "action_config": {"template_event_key": "lifecycle_event"},
        "enabled": True,
    },
)
check.ok(
    "dry-run reports matches for access_granted",
    status == 200 and dry.get("matches", 0) >= 1,
    f"{dry.get('matches', 0)} matches of {dry.get('scanned', 0)}",
)
_, after_rules = request("GET", "/api/automation/rules?limit=200")
after_rule_count = (
    after_rules.get("total", 0) if isinstance(after_rules, dict) else len(after_rules or [])
)
check.ok("dry-run wrote no rule", after_rule_count == before_rule_count)

# --- 6. notify action delivers the lifecycle_event mail -----------------------------------
_, notify_rule = request(
    "POST",
    "/api/automation/rules",
    {
        "name": "L access_granted notify",
        "event_type": "access_granted",
        "condition": "always",
        "condition_value": None,
        "action": "notify",
        "action_config": {"template_event_key": "lifecycle_event"},
        "enabled": True,
    },
)
check.ok("notify rule created", notify_rule.get("id") is not None, f"id={notify_rule.get('id')}")
status, notify_eval = request("POST", "/api/automation/evaluate")
check.ok(
    "notify rule fires for access_granted events",
    status == 200 and notify_eval.get("fired", 0) >= 2 and notify_eval.get("errors") == 0,
    json.dumps(notify_eval, default=str),
)
request("POST", "/api/email/pump")
time.sleep(0.3)
request("POST", "/api/email/pump")
check.ok(
    "notify action delivered the lifecycle_event mail",
    find_in_mailpit("Identity event: access_granted") is not None,
)

# --- 7. mark action changes the identity state and announces it ---------------------------
_, mark_rule = request(
    "POST",
    "/api/automation/rules",
    {
        "name": "L access_removed mark",
        "event_type": "access_removed",
        "condition": "always",
        "condition_value": None,
        "action": "mark",
        "action_config": {"target": "lifecycle_state", "value": "inactive"},
        "enabled": True,
    },
)
check.ok("mark rule created", mark_rule.get("id") is not None, f"id={mark_rule.get('id')}")
status, mark_eval = request("POST", "/api/automation/evaluate")
check.ok(
    "mark rule fires for access_removed",
    status == 200 and mark_eval.get("fired", 0) >= 1 and mark_eval.get("errors") == 0,
    json.dumps(mark_eval, default=str),
)
bob_after = identity_by_email("life.bob@example.com")
check.ok(
    "mark action changed the identity lifecycle_state",
    bob_after is not None and bob_after.get("lifecycle_state") == "inactive",
    f"lifecycle_state={bob_after.get('lifecycle_state') if bob_after else None}",
)
request("POST", "/api/email/pump")
time.sleep(0.3)
request("POST", "/api/email/pump")
check.ok(
    "mark action announced the change",
    find_in_mailpit("Identity event: access_removed") is not None,
)

# --- 8. clone a seeded default -> draft -> tune + enable -> fires -------------------------
_, rules_before_clone = request("GET", "/api/automation/rules?limit=200")
rule_rows = (
    rules_before_clone.get("items", [])
    if isinstance(rules_before_clone, dict)
    else (rules_before_clone or [])
)
seeded_remove = next(
    (
        r
        for r in rule_rows
        if r.get("event_type") == "leaver"
        and r.get("action") == "task"
        and (r.get("action_config") or {}).get("task_kind") == "remove"
        and r.get("condition") == "always"
    ),
    None,
)
check.ok("seeded leaver remove template present", seeded_remove is not None)
status, cloned = request("POST", f"/api/automation/rules/{seeded_remove['id']}/clone")
check.ok(
    "clone returns a disabled draft with a (copy) name",
    status == 201
    and cloned.get("enabled") is False
    and cloned.get("name") == f"{seeded_remove['name']} (copy)",
    json.dumps(cloned, default=str),
)
check.ok(
    "clone copies the source event/condition/action",
    cloned.get("event_type") == "leaver"
    and cloned.get("condition") == "always"
    and cloned.get("action") == "task"
    and (cloned.get("action_config") or {}).get("task_kind") == "remove",
)
_, rules_after_clone = request("GET", "/api/automation/rules?limit=200")
after_rows = (
    rules_after_clone.get("items", [])
    if isinstance(rules_after_clone, dict)
    else (rules_after_clone or [])
)
source_rule = next((r for r in after_rows if r.get("id") == seeded_remove["id"]), None)
check.ok(
    "source rule unchanged by clone",
    source_rule is not None and source_rule.get("enabled") is True,
)

# Tune the clone into a bespoke explicit rule and derive a fresh leaver event for Alice.
status, tuned = request(
    "PUT",
    f"/api/automation/rules/{cloned['id']}",
    {
        "name": "Alice leaver remove (bespoke)",
        "event_type": "leaver",
        "condition": "source",
        "condition_value": {"source_id": source_id},
        "action": "task",
        "action_config": {"task_kind": "remove"},
        "enabled": True,
    },
)
check.ok("clone tuned + enabled", status == 200 and tuned.get("enabled") is True)

if _upload_csv(source_id, CSV_V3) != 202:
    check.ok("upload CSV v3 (Alice terminated) accepted", False)
deadline = time.monotonic() + 30
while time.monotonic() < deadline:
    if len(lifecycle_events("leaver", source_id)) >= 2:
        break
    time.sleep(0.5)
check.ok(
    "fresh leaver event derived for Alice",
    len(lifecycle_events("leaver", source_id)) >= 2,
)

status, clone_eval = request("POST", "/api/automation/evaluate")
check.ok(
    "tuned clone fires for the new leaver",
    status == 200 and clone_eval.get("fired", 0) >= 1 and clone_eval.get("errors") == 0,
    json.dumps(clone_eval, default=str),
)
alice_remove_tasks = [
    t
    for t in remediation_tasks()
    if t.get("kind") == "remove" and t.get("identity_id") == alice["id"]
]
check.ok("clone opened a remove task for Alice", len(alice_remove_tasks) == 1)

# --- 9. RBAC: an auditor cannot save or clone a rule --------------------------------------
request(
    "POST",
    "/api/users",
    {
        "username": "lifecycle-auditor",
        "password": "Auditor-Pass-12345",
        "email": "lifecycle-auditor@example.com",
        "role": "auditor",
    },
)
auditor = user_by_username("lifecycle-auditor")
check.ok("auditor created", auditor is not None)
request("POST", "/api/auth/logout", {})
request(
    "POST",
    "/api/auth/login",
    {"username": "lifecycle-auditor", "password": "Auditor-Pass-12345"},
)
status, _ = request(
    "POST",
    "/api/automation/rules",
    {
        "name": "auditor rule",
        "event_type": "joiner",
        "condition": "always",
        "condition_value": None,
        "action": "notify",
        "action_config": {"template_event_key": "lifecycle_event"},
        "enabled": True,
    },
)
check.ok("auditor cannot create a rule", status == 403, f"status={status}")
status, _ = request("POST", f"/api/automation/rules/{seeded_remove['id']}/clone")
check.ok("auditor cannot clone a rule", status == 403, f"status={status}")
request("POST", "/api/auth/logout", {})
request("POST", "/api/auth/login", {"username": USERNAME, "password": PASSWORD})
request("DELETE", f"/api/users/{auditor['id']}")

# --- 10. identity timeline merges lifecycle + audit entries -------------------------------
status, timeline = request("GET", f"/api/identities/{alice['id']}/timeline?limit=200")
timeline_items = timeline.get("items", []) if isinstance(timeline, dict) else (timeline or [])
kinds = {item.get("kind") for item in timeline_items}
check.ok(
    "identity timeline merges lifecycle events and audit",
    status == 200 and "lifecycle_event" in kinds and "audit" in kinds,
    f"{len(timeline_items)} entries ({', '.join(sorted(kinds))})",
)

status, audit = request("GET", "/api/audit/verify")
check.ok("audit chain verifies", status == 200 and audit.get("ok") is True, f"ok={audit.get('ok')}")
status, audit_log = request("GET", "/api/audit?limit=200")
actions = {item["action"] for item in (audit_log or {}).get("items", [])}
check.ok(
    "automation actions are audited",
    {
        "automation.rule_fired",
        "automation.rule_failed",
        "automation.rule_create",
        "automation.rule_clone",
    }
    & actions,
    ", ".join(sorted(a for a in actions if a.startswith("automation."))),
)

# --- cleanup: remove the bespoke rules and the seeded source ------------------------------
request("DELETE", f"/api/automation/rules/{notify_rule['id']}")
request("DELETE", f"/api/automation/rules/{mark_rule['id']}")
request("DELETE", f"/api/automation/rules/{cloned['id']}")
if source is not None:
    request("DELETE", f"/api/sources/{source_id}")

print(f"\n{check.passed} checks passed.")
