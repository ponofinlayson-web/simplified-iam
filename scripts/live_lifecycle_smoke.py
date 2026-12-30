#!/usr/bin/env python3
"""Live smoke test for Phase L lifecycle events + bounded automation rules (>= 14 checks).

Boots nothing itself. The production image does not contain ``scripts/``, so copy the script
into the app container and run it with the app interpreter so the compose hostname ``mailpit``
resolves (the ``mailpit`` overlay must already be up):

    docker cp scripts/live_lifecycle_smoke.py <app>:/tmp/live_lifecycle_smoke.py
    docker exec <app> /app/.venv/bin/python /tmp/live_lifecycle_smoke.py http://127.0.0.1:8095

Run it *after* ``smoke.py`` (which leaves a healthy DB config / data volume). It seeds its own
authoritative delimited-file source whose identity profile maps ``lifecycle_state <- status``,
then exercises:

1.  the first sync derives ``joiner`` and ``access_granted`` events,
2.  re-syncing the same file derives nothing new (idempotent),
3.  a changed file derives ``mover``, ``leaver`` and ``access_removed``,
4.  bounded automation rules (notify + mark) fire each unprocessed event exactly once,
5.  the ``notify`` action delivers the lifecycle_event mail to Mailpit,
6.  the ``mark`` action mutates the identity exactly as configured,
7.  the dry-run preview reports matches without writing anything,
8.  the identity timeline merges lifecycle + audit entries and the audit chain verifies.

Every assertion prints; the first failure exits non-zero.

Environment:
    SIA_SMOKE_USERNAME / SIA_SMOKE_PASSWORD   admin credentials (default admin/admin)
    SIA_API_BASE                              default http://127.0.0.1:8095
    SIA_MAILPIT_URL                           default http://mailpit:8025
"""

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

# --- 4. bounded automation rules fire each unprocessed event once -------------------------
_, notify_rule = request(
    "POST",
    "/api/automation/rules",
    {
        "name": "L leaver notify",
        "event_type": "leaver",
        "condition": "always",
        "condition_value": None,
        "action": "notify",
        "action_config": {"template_event_key": "lifecycle_event"},
        "enabled": True,
    },
)
_, mark_rule = request(
    "POST",
    "/api/automation/rules",
    {
        "name": "L mover mark",
        "event_type": "mover",
        "condition": "always",
        "condition_value": None,
        "action": "mark",
        "action_config": {"target": "is_active", "value": False},
        "enabled": True,
    },
)
check.ok(
    "automation rules created",
    notify_rule.get("id") and mark_rule.get("id"),
    f"notify={notify_rule.get('id')} mark={mark_rule.get('id')}",
)

status, first_eval = request("POST", "/api/automation/evaluate")
check.ok(
    "evaluate fires the leaver notify + mover mark",
    status == 200 and first_eval.get("fired") == 2 and first_eval.get("errors") == 0,
    json.dumps(first_eval, default=str),
)

status, second_eval = request("POST", "/api/automation/evaluate")
check.ok(
    "re-evaluate fires nothing (fire-once ledger)",
    status == 200 and second_eval.get("fired") == 0,
    json.dumps(second_eval, default=str),
)

# --- 5. notify action delivered the lifecycle_event mail ----------------------------------
request("POST", "/api/email/pump")
time.sleep(0.3)
request("POST", "/api/email/pump")
mail = find_in_mailpit("Identity event: leaver")
check.ok("leaver notification delivered to Mailpit", mail is not None)
if mail:
    check.ok(
        "leaver notification names the leaver",
        "Bob Leaving" in (mail.get("Subject", "") + " " + (mail.get("Snippet", "") or "")),
    )

# --- 6. mark action mutated the identity exactly as configured ----------------------------
alice_after = identity_by_email("life.alice@example.com")
check.ok(
    "mark action set the mover identity inactive",
    alice_after is not None and alice_after.get("is_active") is False,
    f"is_active={alice_after.get('is_active') if alice_after else None}",
)

# --- 7. dry-run preview reports matches without writing -----------------------------------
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

# --- 8. identity timeline merges lifecycle + audit entries --------------------------------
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
    {"automation.rule_fired", "automation.rule_failed", "automation.rule_create"} & actions,
    ", ".join(sorted(a for a in actions if a.startswith("automation."))),
)

# --- cleanup: remove the rules and the seeded source --------------------------------------
request("DELETE", f"/api/automation/rules/{notify_rule['id']}")
request("DELETE", f"/api/automation/rules/{mark_rule['id']}")
if source is not None:
    request("DELETE", f"/api/sources/{source_id}")

print(f"\n{check.passed} checks passed.")
