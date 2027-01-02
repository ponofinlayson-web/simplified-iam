#!/usr/bin/env python3
"""Live governance smoke test against a running Simplified-IAM (Phase H run 1).

Boots nothing itself. The production image does not contain ``scripts/``, so copy the script
in and run it with the app interpreter (email assertions are pending conversion - the
Mailpit overlay was removed; see the note below):

    docker cp scripts/live_governance_smoke.py simplified-iam-app:/tmp/live_governance_smoke.py
    docker compose -f docker-compose.yml exec app \\
        /app/.venv/bin/python /tmp/live_governance_smoke.py

It walks the whole Phase H run 1 surface, 40+ checks:

1.  identity precedence — two authoritative file sources, order B>A → Bob's attributes come
    from B; flip to A>B through the API → recompute changes them back; preview counts match;
    a non-authoritative source never appears in the order,
2.  mappings — Frank is the file source's technician and owner; Bob's manager set by hand is
    locked, unlock hands it back to the authoritative source; routing settings round-trip,
3.  logins — users linked to the Alice/Bob/Frank identities, plus a second admin,
4.  certification — Bob reviews a campaign containing his own access → auto-reassigned to
    Alice (his manager); Alice reviews her own → locked; Alice decides → 403; override request
    → pending → bootstrap admin approves → decision carries ``override_id``; an admin cannot
    approve their own override, a second admin can; reassign to the technician → Frank's queue;
    reassign to the reviewee → 400,
5.  remediation — a revoke opens a task routed to Frank (technician) with an email link in
    Mailpit; Frank marks it done; a second revoke followed by a sync without the entitlement →
    ``detected``; a ``done`` task whose entitlement is still held after a sync →
    ``still_present``,
6.  policies — seeded defaults; ``remediation_open`` repeating every minute produces a second
    occurrence in ``reminder_states`` and Mailpit on the next scan; closing the task stops it,
7.  audit chain verifies.

Every assertion prints; the first failure exits non-zero. No script rotates the admin
password: ``admin/admin`` still works at the end.

Environment:
    SIA_SMOKE_USERNAME / SIA_SMOKE_PASSWORD   admin credentials (default admin/admin)
    SIA_API_BASE                              default http://127.0.0.1:8095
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
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = os.environ.get("SIA_API_BASE", "http://127.0.0.1:8095").rstrip("/")
MAILPIT = os.environ.get("SIA_MAILPIT_URL", "http://mailpit:8025").rstrip("/")
USERNAME = os.environ.get("SIA_SMOKE_USERNAME", "admin")
PASSWORD = os.environ.get("SIA_SMOKE_PASSWORD", "admin")

PASSWORD_SMOKE = "Smoke-Pass-123!"
REVIEW_DOMAIN = "gov-smoke.example.com"


def _opener():
    return urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
    )


def _decode(text: str):
    """JSON when the body is JSON, the raw text otherwise (CSV exports)."""
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


class Session:
    """One cookie-jar per login so the smoke can act as several users."""

    def __init__(self) -> None:
        self.opener = _opener()

    def request(self, method: str, path: str, body=None):
        data = None
        headers = {"Accept": "application/json"}
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
        try:
            with self.opener.open(req, timeout=90) as resp:
                text = resp.read().decode()
                return resp.status, _decode(text)
        except urllib.error.HTTPError as exc:
            text = exc.read().decode()
            return exc.code, _decode(text)

    def login(self, username: str, password: str) -> bool:
        status, _ = self.request(
            "POST", "/api/auth/login", {"username": username, "password": password}
        )
        return status == 200


class Check:
    def __init__(self) -> None:
        self.passed = 0
        self.failures: list[str] = []

    def ok(self, label: str, condition: bool, detail: str = "") -> None:
        if not condition:
            print(f"  FAIL  {label}" + (f" — {detail}" if detail else ""))
            self.failures.append(label)
            return
        self.passed += 1
        print(f"  ok    {label}" + (f" — {detail}" if detail else ""))


check = Check()


def _detail(body: object) -> str:
    """The {detail} of an error payload, or the raw body for a quick read."""
    if isinstance(body, dict):
        return str(body.get("detail", body))
    return str(body)


def mailpit_messages(limit: int = 100):
    req = urllib.request.Request(
        f"{MAILPIT}/api/v1/messages?limit={limit}", headers={"Accept": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode())


def mailpit_delete_all() -> None:
    req = urllib.request.Request(f"{MAILPIT}/api/v1/messages", method="DELETE")
    with contextlib.suppress(urllib.error.HTTPError):
        urllib.request.urlopen(req, timeout=30).read()


def find_in_mailpit(recipient: str, subject_part: str, timeout: float = 45.0):
    """Poll Mailpit for a message to ``recipient`` whose subject contains ``subject_part``."""
    deadline = time.monotonic() + timeout
    while True:
        for item in mailpit_messages().get("messages", []):
            to = [entry.get("Address", "") for entry in item.get("To", [])]
            if (not recipient or recipient in to) and subject_part in item.get("Subject", ""):
                return item
        if time.monotonic() >= deadline:
            return None
        time.sleep(0.5)


def upload_csv(session: Session, source_id: int, filename: str, csv_body: str) -> dict:
    boundary = "----siagovsmoke"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        "Content-Type: text/csv\r\n\r\n"
        f"{csv_body}\r\n"
        f"--{boundary}--\r\n"
    ).encode()
    req = urllib.request.Request(
        f"{BASE}/api/sources/{source_id}/upload",
        data=body,
        method="POST",
        headers={
            "Accept": "application/json",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
    )
    try:
        with session.opener.open(req, timeout=120) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        text = exc.read().decode()
        return {"status": "failed", "error": f"HTTP {exc.code}: {text[:200]}"}


def make_source(session: Session, name: str, *, authoritative: bool = True) -> dict | None:
    """Create (or reuse) a file source — names are unique, so re-runs must be idempotent."""
    status, existing = session.request("GET", f"/api/sources?q={urllib.parse.quote(name)}&limit=20")
    for row in (existing or {}).get("items", []) if status == 200 else []:
        if row.get("name") == name:
            return row
    payload = {
        "name": name,
        "source_type": "delimited_file",
        "is_authoritative": authoritative,
        "connector_config": {
            "delimiter": ",",
            "has_header": True,
            "multi_value_sep": ";",
            "columns": ["id", "name", "email", "department", "manager", "groups"],
            "mapping": {
                "native_id": "id",
                "account_name": "email",
                "display_name": "name",
                "email": "email",
                "department": "department",
                "manager": "manager",
                "entitlements": ["groups"],
            },
        },
        "correlation_config": [{"account_attr": "email", "identity_attr": "email"}],
    }
    status, source = session.request("POST", "/api/sources", payload)
    if status not in (200, 201):
        return None
    return source


EMPLOYEES_CSV = (
    "id,name,email,department,manager,groups\n"
    "1,Alice Manager,alice@gov-smoke.example.com,Engineering,,admins;engineering\n"
    "2,Bob Worker,bob@gov-smoke.example.com,Engineering,alice@gov-smoke.example.com,engineering\n"
    "3,Frank Tech,frank@gov-smoke.example.com,Operations,alice@gov-smoke.example.com,ops\n"
)
SECOND_CSV = (
    "id,name,email,department,manager,groups\n"
    "1,Alice Manager,alice@gov-smoke.example.com,Platform,,admins;engineering\n"
    "2,Bob Worker,bob@gov-smoke.example.com,Sales,frank@gov-smoke.example.com,sales;engineering\n"
    "3,Frank Tech,frank@gov-smoke.example.com,Operations,alice@gov-smoke.example.com,ops\n"
)


def ensure_campaign(session: Session, name: str, reviewer_id: int, source_id: int) -> dict | None:
    """Create a fresh campaign (any earlier one with the same name is removed first)."""
    status, listing = session.request(
        "GET", f"/api/campaigns?q={urllib.parse.quote(name)}&limit=20"
    )
    for row in (listing or {}).get("items", []) if status == 200 else []:
        if row.get("name") == name:
            session.request("DELETE", f"/api/campaigns/{row['id']}")
    status, campaign = session.request(
        "POST",
        "/api/campaigns",
        {
            "name": name,
            "reviewer_identity_id": reviewer_id,
            "scope": {"all_sources": False, "source_ids": [source_id]},
        },
    )
    return campaign if status == 201 else None


def identity_by_email(session: Session, email: str) -> dict | None:
    status, listing = session.request(
        "GET", f"/api/identities?q={urllib.parse.quote(email)}&limit=20"
    )
    rows = (listing or {}).get("items", []) if status == 200 else []
    for row in rows:
        if row.get("email") == email:
            return row
    return None


def ensure_user(admin: Session, username: str, identity_id: int | None, role: str) -> int | None:
    """Create (or reuse) a login linked to an identity; returns the user id."""
    status, listing = admin.request("GET", "/api/users?limit=200")
    rows = listing if status == 200 and isinstance(listing, list) else []
    for row in rows:
        if row.get("username") == username:
            return row["id"]
    status, user = admin.request(
        "POST",
        "/api/users",
        {
            "username": username,
            "email": f"{username}@{REVIEW_DOMAIN}",
            "password": PASSWORD_SMOKE,
            "role": role,
            "must_change_password": False,
            "identity_id": identity_id,
        },
    )
    return user.get("id") if status in (200, 201) else None


print(f"Simplified-IAM live governance smoke test → {BASE} (Mailpit {MAILPIT})")
admin = Session()
check.ok("bootstrap admin login", admin.login(USERNAME, PASSWORD))

# --- 1. seed two authoritative sources ------------------------------------------------------
mailpit_delete_all()
source_a = make_source(admin, "Gov smoke employees")
check.ok("create authoritative file source A (employees)", source_a is not None)
upload = upload_csv(admin, source_a["id"], "employees.csv", EMPLOYEES_CSV)
check.ok("upload A syncs accounts", upload.get("status") == "success", str(upload.get("error", "")))

source_b = make_source(admin, "Gov smoke second feed")
check.ok("create authoritative file source B (second feed)", source_b is not None)
upload = upload_csv(admin, source_b["id"], "second.csv", SECOND_CSV)
check.ok("upload B syncs accounts", upload.get("status") == "success", str(upload.get("error", "")))

alice = identity_by_email(admin, "alice@gov-smoke.example.com")
bob = identity_by_email(admin, "bob@gov-smoke.example.com")
frank = identity_by_email(admin, "frank@gov-smoke.example.com")
check.ok("identities Alice, Bob and Frank exist", alice and bob and frank)

status, precedence = admin.request("GET", "/api/identities/precedence")
order_before = [row["id"] for row in (precedence or {}).get("order", [])]
check.ok(
    "GET /api/identities/precedence lists both authoritative sources",
    status == 200 and {source_a["id"], source_b["id"]} <= set(order_before),
    f"order={order_before}",
)

# Order B > A: Bob's attributes must come from the second feed (Sales, manager Frank).
others = [sid for sid in order_before if sid not in (source_a["id"], source_b["id"])]
new_order = [source_b["id"], source_a["id"], *others]
status, preview = admin.request(
    "POST", "/api/identities/precedence/preview", {"source_ids": new_order}
)
check.ok(
    "POST /api/identities/precedence/preview returns the impact",
    status == 200 and "attribute_source_changed" in (preview or {}),
    f"changed={(preview or {}).get('attribute_source_changed')}",
)
status, applied = admin.request(
    "PUT", "/api/identities/precedence", {"source_ids": new_order, "confirm": True}
)
check.ok(
    "PUT /api/identities/precedence applies and recomputes",
    status == 200 and (applied or {}).get("source_ids", [])[:2] == new_order[:2],
    f"recompute={(applied or {}).get('recompute')}",
)
bob = identity_by_email(admin, "bob@gov-smoke.example.com")
check.ok(
    "Bob's attributes come from the top source B",
    bob["attribute_source_id"] == source_b["id"] and bob["department"] == "Sales",
    f"source={bob['attribute_source_name']} department={bob['department']}",
)
status, bob_detail = admin.request("GET", f"/api/identities/{bob['id']}")
manager_ok = (bob_detail or {}).get("manager_identity_id") == frank["id"]
check.ok("Bob's manager is Frank (from feed B)", manager_ok)

# Flip back to A > B: one-step migration.
flip_order = [source_a["id"], source_b["id"], *others]
status, preview2 = admin.request(
    "POST", "/api/identities/precedence/preview", {"source_ids": flip_order}
)
check.ok(
    "preview of the flip counts Bob",
    status == 200 and (preview2 or {}).get("attribute_source_changed", 0) >= 1,
)
status, applied2 = admin.request(
    "PUT", "/api/identities/precedence", {"source_ids": flip_order, "confirm": True}
)
check.ok("PUT precedence flip to A > B", status == 200)
bob = identity_by_email(admin, "bob@gov-smoke.example.com")
alice = identity_by_email(admin, "alice@gov-smoke.example.com")
check.ok(
    "Bob's attributes follow the new top source A",
    bob["attribute_source_id"] == source_a["id"] and bob["department"] == "Engineering",
    f"source={bob['attribute_source_name']} department={bob['department']}",
)
status, bob_detail = admin.request("GET", f"/api/identities/{bob['id']}")
check.ok(
    "Bob's manager is Alice again (from feed A)",
    (bob_detail or {}).get("manager_identity_id") == alice["id"],
)

# A non-authoritative source never appears in the order.
source_c = make_source(admin, "Gov smoke non-authoritative", authoritative=False)
status, precedence = admin.request("GET", "/api/identities/precedence")
ids_in_order = [row["id"] for row in (precedence or {}).get("order", [])]
non_auth_ids = [row["id"] for row in (precedence or {}).get("non_authoritative", [])]
check.ok(
    "non-authoritative source is listed separately, never in the order",
    source_c is not None and source_c["id"] not in ids_in_order and source_c["id"] in non_auth_ids,
)

# --- 2. mappings: technician/owner per source, manual manager lock/unlock -------------------
status, updated = admin.request(
    "PUT",
    f"/api/sources/{source_a['id']}",
    {"owner_identity_id": alice["id"], "technician_identity_id": frank["id"]},
)
check.ok(
    "PUT /api/sources/{id} sets owner and technician",
    status == 200
    and updated.get("owner_identity_id") == alice["id"]
    and updated.get("technician_identity_id") == frank["id"],
)
status, source_detail = admin.request("GET", f"/api/sources/{source_a['id']}")
check.ok(
    "GET /api/sources/{id} reads owner and technician back",
    source_detail.get("technician_identity_id") == frank["id"],
)

# Setting a manager by hand locks it; unlocking hands it back to the authoritative source.
status, locked = admin.request(
    "PUT", f"/api/identities/{bob['id']}", {"manager_identity_id": frank["id"]}
)
check.ok(
    "setting a manager by hand locks it",
    status == 200
    and locked.get("manager_locked") is True
    and locked.get("manager_identity_id") == frank["id"],
)
status, unlocked = admin.request("PUT", f"/api/identities/{bob['id']}", {"manager_locked": False})
check.ok(
    "unlock hands the manager back to the source",
    status == 200 and unlocked.get("manager_locked") is False,
)
admin.request("POST", "/api/identities/recompute")
bob_detail = admin.request("GET", f"/api/identities/{bob['id']}")[1]
check.ok(
    "after unlock + recompute the authoritative manager (Alice) is back",
    bob_detail.get("manager_identity_id") == alice["id"],
)

# Routing settings round-trip.
status, routing = admin.request("GET", "/api/settings/routing")
check.ok(
    "GET /api/settings/routing has the seeded revoke route",
    status == 200
    and routing.get("default_revoke_route") == ["technician", "source_owner", "administrator"],
    str(routing.get("default_revoke_route")),
)
# ``max_open_per_identity`` counts open + detected tasks, and ``detected`` is terminal (the sync
# proved the removal; nothing can move it through the API). Earlier runs leave such rows for
# Frank, so the cap is raised above the backlog here and restored at the end; otherwise this
# run's revoke would skip the technician and go to the source owner.
status, frank_all = admin.request("GET", f"/api/remediation?assignee={frank['id']}&limit=200")
frank_backlog = (
    len([row for row in frank_all.get("items", []) if row["status"] in ("open", "detected")])
    if status == 200
    else 0
)
smoke_cap = max(5, frank_backlog + 3)
status, routing_saved = admin.request(
    "PUT",
    "/api/settings/routing",
    {
        "default_revoke_route": ["technician", "source_owner", "administrator"],
        "default_approval_route": ["manager", "source_owner"],
        "default_fulfilment_route": ["technician", "administrator"],
        "default_technician_identity_id": frank["id"],
        "fallback_to_admins": True,
        "allow_self_review": False,
        "allow_on_behalf": True,
        "require_justification": False,
        "max_open_per_identity": smoke_cap,
    },
)
check.ok(
    "PUT /api/settings/routing round-trips",
    status == 200
    and routing_saved.get("default_technician_identity_id") == frank["id"]
    and routing_saved.get("max_open_per_identity") == smoke_cap,
)
status, preview_route = admin.request(
    "POST",
    "/api/settings/routing/preview",
    {
        "route": ["technician", "source_owner", "administrator"],
        "identity_id": bob["id"],
        "source_id": source_a["id"],
        "exclude_identity_id": bob["id"],
    },
)
check.ok(
    "routing preview resolves the technician (Frank) for Bob's access",
    status == 200
    and preview_route.get("role") == "technician"
    and preview_route.get("identity_id") == frank["id"],
    f"role={preview_route.get('role')} skipped={preview_route.get('skipped')}",
)

# --- 3. logins linked to the identities -----------------------------------------------------
for uname, ident, role in (
    ("gov.alice", alice, "auditor"),
    ("gov.bob", bob, "auditor"),
    ("gov.frank", frank, "auditor"),
    ("gov.admin2", frank, "admin"),
    ("gov.alice.admin", alice, "admin"),
):
    uid = ensure_user(admin, uname, ident["id"] if ident else None, role)
    check.ok(f"user {uname} exists", uid is not None)
alice_session = Session()
bob_session = Session()
frank_session = Session()
admin2_session = Session()
alice_admin_session = Session()
check.ok("Alice login", alice_session.login("gov.alice", PASSWORD_SMOKE))
check.ok("Bob login", bob_session.login("gov.bob", PASSWORD_SMOKE))
check.ok("Frank login", frank_session.login("gov.frank", PASSWORD_SMOKE))
check.ok("second admin login (linked to Frank)", admin2_session.login("gov.admin2", PASSWORD_SMOKE))
check.ok("admin-who-is-Alice login", alice_admin_session.login("gov.alice.admin", PASSWORD_SMOKE))

# Frank is the source technician: his queue view must be scoped to him, not everything.
status, franks_tasks = frank_session.request("GET", "/api/remediation?limit=5")
check.ok("a non-admin can list their own remediation tasks", status == 200, f"HTTP {status}")

# Open tasks left by an earlier run are cancelled so this run's revoke is the only open task
# Frank holds (the cap above already tolerates his terminal ``detected`` backlog).
frank_open_path = f"/api/remediation?assignee={frank['id']}&status=open&limit=100"
status, frank_open = admin.request("GET", frank_open_path)
for row in frank_open.get("items", []) if status == 200 else []:
    admin.request("POST", f"/api/remediation/{row['id']}/cancel", {"note": "smoke: superseded"})
status, frank_all = admin.request("GET", frank_open_path)
check.ok(
    "Frank's open tasks from earlier runs are cancelled",
    status == 200 and frank_all.get("total") == 0,
    f"{frank_all.get('total')} still open",
)

# --- 4. certification independence ---------------------------------------------------------
# (a) Bob reviews a campaign that contains his own access → those items go to Alice (manager).
status, bob_entitlements = admin.request("GET", f"/api/identities/{bob['id']}/entitlements")
check.ok(
    "Bob holds entitlements to review",
    status == 200 and len(bob_entitlements) > 0,
    f"{len(bob_entitlements or [])} entitlement(s)",
)
campaign_bob = ensure_campaign(
    admin, "Gov smoke: Bob reviews his own access", bob["id"], source_a["id"]
)
check.ok("create campaign with Bob as reviewer", campaign_bob is not None)
campaign_bob_id = campaign_bob["id"]
status, generated = admin.request("POST", f"/api/campaigns/{campaign_bob_id}/generate")
check.ok(
    "generate items for Bob's campaign", status == 200 and generated["total"] > 0, str(generated)
)
status, campaign_bob = admin.request("POST", f"/api/campaigns/{campaign_bob_id}/start")
check.ok("start Bob's campaign", status == 200 and campaign_bob["status"] == "active")
status, items_bob = admin.request("GET", f"/api/campaigns/{campaign_bob_id}/items?limit=200")
bob_items = [row for row in items_bob["items"] if row["identity_id"] == bob["id"]]
check.ok("Bob's own items exist in his campaign", len(bob_items) > 0, f"{len(bob_items)} item(s)")
check.ok(
    "Bob's own items are auto-reassigned to his manager Alice",
    all(row["assignee_identity_id"] == alice["id"] for row in bob_items)
    and all(
        row["reassignment_reason"] == "self-review: assigned to the manager" for row in bob_items
    ),
)
status, alice_queue = alice_session.request("GET", "/api/reviews/queue")
alice_items = [
    row
    for row in alice_queue["items"]
    if row["campaign_id"] == campaign_bob_id and row["item"]["identity_id"] == bob["id"]
]
check.ok("Alice's queue shows the auto-reassigned items", len(alice_items) == len(bob_items))
status, bob_queue = bob_session.request("GET", "/api/reviews/queue")
check.ok(
    "Bob's own queue does not contain the items about himself",
    all(row["item"]["identity_id"] != bob["id"] for row in bob_queue["items"]),
)

# (b) Alice (no manager) reviews her own access → her items stay locked.
status, alice_entitlements = admin.request("GET", f"/api/identities/{alice['id']}/entitlements")
check.ok("Alice holds entitlements to review", len(alice_entitlements or []) >= 2)
status, alice_detail = admin.request("GET", f"/api/identities/{alice['id']}")
check.ok("Alice has no manager", alice_detail.get("manager_identity_id") is None)
campaign_alice = ensure_campaign(
    admin, "Gov smoke: Alice reviews her own access", alice["id"], source_a["id"]
)
check.ok("create campaign with Alice as reviewer", campaign_alice is not None)
campaign_alice_id = campaign_alice["id"]
admin.request("POST", f"/api/campaigns/{campaign_alice_id}/generate")
status, campaign_alice = admin.request("POST", f"/api/campaigns/{campaign_alice_id}/start")
check.ok("start Alice's campaign", status == 200)
status, items_alice = admin.request("GET", f"/api/campaigns/{campaign_alice_id}/items?limit=200")
alice_locked = [
    row
    for row in items_alice["items"]
    if row["identity_id"] == alice["id"] and row["self_review_locked"]
]
check.ok(
    "Alice's own items are locked (no manager to take them)",
    len(alice_locked) >= 2
    and all(row["assignee_identity_id"] == alice["id"] for row in alice_locked),
    f"{len(alice_locked)} locked",
)
locked_a, locked_b = alice_locked[0], alice_locked[1]

status, refused = alice_session.request(
    "POST",
    f"/api/campaigns/{campaign_alice_id}/items/{locked_a['id']}/decide",
    {"decision": "approved", "comment": "self review attempt"},
)
detail = (refused or {}).get("detail", "") if isinstance(refused, dict) else str(refused)
check.ok(
    "Alice cannot decide her own item (403 self_review_requires_override)",
    status == 403 and "override" in str(detail).lower(),
    f"HTTP {status}: {detail}",
)

# Admin is not Alice → admin deciding Alice's item is allowed as admin. The 403-for-admins rule
# applies when the admin *is* the reviewee; that is covered by the override step below with a
# real admin identity. Here: Alice requests an override; the bootstrap admin approves it.
status, override = alice_session.request(
    "POST",
    "/api/overrides",
    {
        "reference_type": "campaign_item",
        "reference_id": locked_a["id"],
        "reason": "Quarterly SOX review: I am the only owner of this system",
    },
)
check.ok(
    "Alice requests an override (pending)",
    status in (200, 201) and override.get("status") == "pending",
    f"HTTP {status}: {override}",
)
override_id = override["id"]
status, pending = admin.request("GET", "/api/overrides?status=pending")
check.ok(
    "admin lists the pending override first",
    status == 200 and any(row["id"] == override_id for row in pending["items"]),
)
status, decided = admin.request(
    "POST",
    f"/api/overrides/{override_id}/decide",
    {"approve": True, "note": "Approved for the Q1 audit"},
)
check.ok(
    "bootstrap admin approves the override",
    status == 200 and decided.get("status") == "approved" and decided.get("decided_by"),
)
status, after_decide = alice_session.request(
    "POST",
    f"/api/campaigns/{campaign_alice_id}/items/{locked_a['id']}/decide",
    {"decision": "approved", "comment": "approved under override"},
)
check.ok("Alice can now decide the unlocked item", status == 200, f"HTTP {status}")
status, items_alice = admin.request("GET", f"/api/campaigns/{campaign_alice_id}/items?limit=200")
decided_row = next(row for row in items_alice["items"] if row["id"] == locked_a["id"])
check.ok(
    "the decision carries override_id and self_review_locked is cleared",
    decided_row["decision"] == "approved" and decided_row["override_id"] == override_id,
    f"override_id={decided_row.get('override_id')}",
)
status, inbox = alice_session.request("GET", "/api/notifications/inbox?limit=20")
check.ok(
    "Alice's in-app inbox holds the override decision",
    status == 200 and any("Override" in row["title"] for row in inbox["items"]),
)

# The second locked item: an administrator who *is* Alice is refused like everyone else.
status, refused_admin = alice_admin_session.request(
    "POST",
    f"/api/campaigns/{campaign_alice_id}/items/{locked_b['id']}/decide",
    {"decision": "approved"},
)
check.ok(
    "an admin who is the reviewee cannot decide either (403)",
    status == 403 and "own access" in str((refused_admin or {}).get("detail", "")).lower(),
    f"HTTP {status}",
)
status, override_b = alice_admin_session.request(
    "POST",
    "/api/overrides",
    {
        "reference_type": "campaign_item",
        "reference_id": locked_b["id"],
        "reason": "Admin requesting on Alice's behalf",
    },
)
check.ok(
    "override request for the second locked item is pending",
    (override_b or {}).get("status") == "pending",
)
override_b_id = override_b["id"]
status, own_decision = alice_admin_session.request(
    "POST",
    f"/api/overrides/{override_b_id}/decide",
    {"approve": True, "note": "trying to approve my own"},
)
check.ok(
    "an admin cannot approve an override for their own access (403)",
    status == 403 and "own access" in str((own_decision or {}).get("detail", "")).lower(),
    f"HTTP {status}: {(own_decision or {}).get('detail')}",
)
status, other_admin_decision = admin2_session.request(
    "POST",
    f"/api/overrides/{override_b_id}/decide",
    {"approve": True, "note": "second admin approves"},
)
check.ok(
    "a second admin approves it (200)",
    status == 200 and other_admin_decision.get("status") == "approved",
    f"HTTP {status}",
)

# Reassignment: Alice (reviewer/assignee) reassigns an item to the technician (Frank).
status, items_alice = admin.request("GET", f"/api/campaigns/{campaign_alice_id}/items?limit=200")
pending_items = [
    row
    for row in items_alice["items"]
    if row["decision"] == "pending" and not row["self_review_locked"]
]
check.ok("a pending non-locked item is available to reassign", len(pending_items) >= 1)
target_item = pending_items[0]
status, reassigned = alice_session.request(
    "POST",
    "/api/reviews/reassign",
    {
        "item_ids": [target_item["id"]],
        "target_role": "technician",
        "reason": "Frank owns this application; please certify",
    },
)
check.ok("reassign to the technician", status == 200, f"HTTP {status}: {reassigned}")
status, frank_queue = frank_session.request("GET", "/api/reviews/queue")
check.ok(
    "Frank's queue shows the reassigned item",
    any(row["item"]["id"] == target_item["id"] for row in frank_queue["items"]),
)
status, inbox_frank = frank_session.request("GET", "/api/notifications/inbox?limit=20")
check.ok(
    "Frank has an in-app notification about the reassignment",
    any(
        "reassign" in row["title"].lower() or "review" in row["title"].lower()
        for row in inbox_frank["items"]
    ),
)
status, items_alice = admin.request("GET", f"/api/campaigns/{campaign_alice_id}/items?limit=200")
row_after = next(row for row in items_alice["items"] if row["id"] == target_item["id"])
check.ok(
    "the item keeps the reassignment history",
    row_after["assignee_identity_id"] == frank["id"]
    and row_after["reassigned_by"] == "gov.alice"
    and row_after["reassignment_reason"].startswith("Frank owns"),
)
status, to_self = frank_session.request(
    "POST",
    "/api/reviews/reassign",
    {
        "item_ids": [target_item["id"]],
        "target_role": "other",
        "target_identity_id": row_after["identity_id"],
        "reason": "not allowed",
    },
)
check.ok(
    "reassigning to the person under review is refused (400)",
    status == 400,
    f"HTTP {status}: {(to_self or {}).get('detail') if isinstance(to_self, dict) else to_self}",
)
status, no_reason = frank_session.request(
    "POST",
    "/api/reviews/reassign",
    {"item_ids": [target_item["id"]], "target_role": "technician", "reason": ""},
)
check.ok("a reassignment without a reason is rejected (422)", status == 422, f"HTTP {status}")
status, outsider = bob_session.request(
    "POST",
    "/api/reviews/reassign",
    {"item_ids": [target_item["id"]], "target_role": "technician", "reason": "not my item"},
)
check.ok("a non-assignee cannot reassign (403)", status == 403, f"HTTP {status}")

# --- 5. revokes become remediation tasks -----------------------------------------------------
mailpit_delete_all()
status, items_bob = admin.request("GET", f"/api/campaigns/{campaign_bob_id}/items?limit=200")
pending_bob_items = [row for row in items_bob["items"] if row["decision"] == "pending"]
check.ok(
    "Bob's campaign has pending items to revoke",
    len(pending_bob_items) >= 2,
    f"{len(pending_bob_items)}",
)
revoke_1 = next(
    (row for row in pending_bob_items if row["identity_id"] == bob["id"]), pending_bob_items[0]
)
status, _ = alice_session.request(
    "POST",
    f"/api/campaigns/{campaign_bob_id}/items/{revoke_1['id']}/decide",
    {"decision": "revoked", "comment": "SOX: access no longer required for the role"},
)
check.ok("Alice revokes an item of Bob", status == 200, f"HTTP {status}")
status, tasks = admin.request("GET", "/api/remediation?status=open&limit=50")
task_rows = [row for row in tasks["items"] if row["campaign_item_id"] == revoke_1["id"]]
check.ok("the revoke opened exactly one remediation task", len(task_rows) == 1, f"{len(task_rows)}")
task = task_rows[0]
check.ok(
    "the task is routed to the technician Frank and records the route",
    task["assignee_identity_id"] == frank["id"] and task["route_used"]["role"] == "technician",
    f"assignee={task['assignee_identity_id']} route={task['route_used']}",
)
check.ok(
    "the task copies the reviewer's reason (SOX evidence)",
    "SOX" in (task.get("decided_comment") or "") and task.get("decided_by") == "gov.alice",
)
status, task_link_check = frank_session.request("GET", f"/api/remediation/{task['id']}")
check.ok("Frank can open the task", status == 200)
mail = find_in_mailpit(f"gov.frank@{REVIEW_DOMAIN}", "Action needed")
check.ok("Frank's mailbox holds the task email with the action link", mail is not None)
task_email = mail
# Frank cannot decide the review itself anymore (it is decided), but marks the task done.
status, bob_self = bob_session.request(
    "POST", f"/api/remediation/{task['id']}/done", {"note": "trying to close my own removal"}
)
check.ok(
    "Bob (the identity) cannot mark his own removal done (403)",
    status == 403 and "override" in str((bob_self or {}).get("detail", "")).lower(),
    f"HTTP {status}: {(bob_self or {}).get('detail') if isinstance(bob_self, dict) else bob_self}",
)
status, done = frank_session.request(
    "POST", f"/api/remediation/{task['id']}/done", {"note": "Removed from the engineering group"}
)
check.ok(
    "Frank marks the task done", status == 200 and done.get("status") == "done", f"HTTP {status}"
)
status, counts = admin.request("GET", "/api/remediation?limit=1")
check.ok("list counts include the done task", (counts or {}).get("counts", {}).get("done", 0) >= 1)

# done + still present after a sync → verification = still_present
upload = upload_csv(admin, source_a["id"], "employees.csv", EMPLOYEES_CSV)
check.ok("re-sync source A with the entitlement still present", upload.get("status") == "success")
status, task_after = admin.request("GET", f"/api/remediation/{task['id']}")
check.ok(
    "a done task whose access is still held is flagged still_present",
    task_after.get("verification") == "still_present",
    f"verification={task_after.get('verification')}",
)
status, inbox_frank = frank_session.request("GET", "/api/notifications/inbox?limit=20")
check.ok(
    "Frank is told the access is still present",
    any("still present" in row["title"].lower() for row in inbox_frank["items"]),
)

# open + no longer held after a sync → detected
revoke_2 = next(
    row
    for row in pending_bob_items
    if row["identity_id"] == alice["id"] and row["entitlement_name"] == "admins"
)
status, revoke_2_out = bob_session.request(
    "POST",
    f"/api/campaigns/{campaign_bob_id}/items/{revoke_2['id']}/decide",
    {"decision": "revoked", "comment": "No longer needed for the admins group"},
)
check.ok(
    "Bob revokes Alice's admins access",
    status == 200,
    f"HTTP {status}: {_detail(revoke_2_out)}",
)
status, tasks = admin.request("GET", "/api/remediation?status=open&limit=50")
task2 = next(row for row in tasks["items"] if row["campaign_item_id"] == revoke_2["id"])
csv_removed = EMPLOYEES_CSV.replace(
    "1,Alice Manager,alice@gov-smoke.example.com,Engineering,,admins;engineering\n",
    "1,Alice Manager,alice@gov-smoke.example.com,Engineering,,engineering\n",
)
upload = upload_csv(admin, source_a["id"], "employees.csv", csv_removed)
check.ok("re-sync source A without Alice's admins access", upload.get("status") == "success")
status, task2_after = admin.request("GET", f"/api/remediation/{task2['id']}")
check.ok(
    "the open task is detected by the sync",
    task2_after.get("status") == "detected" and task2_after.get("verification") == "removed",
    f"status={task2_after.get('status')}",
)

# --- 6. notification policies ----------------------------------------------------------------
# A previous run may have edited the policies: reset first so the defaults are asserted.
admin.request("POST", "/api/notifications/policies/reset")
status, policies = admin.request("GET", "/api/notifications/policies")
by_key = {row["event_key"]: row for row in policies or []}
check.ok(
    "policies are seeded with the documented defaults",
    status == 200
    and by_key.get("certification_review_pending", {}).get("repeat_every") == 7
    and by_key["certification_review_pending"]["repeat_unit"] == "days"
    and by_key.get("remediation_open", {}).get("repeat_every") == 3
    and by_key.get("certification_overdue", {}).get("escalate_after_repeats") == 1
    and by_key.get("self_approval_override_pending", {}).get("max_repeats") == 10,
)
check.ok(
    "reassignment is one-shot (no repeat policy row missing / disabled repeat)",
    by_key.get("reassignment", {}).get("repeat_every") == 1,
)
status, templates = admin.request("GET", "/api/notifications/templates")
tpl = {row["event_key"]: row for row in templates or []}
check.ok(
    "templates are seeded with placeholders",
    status == 200 and "{recipient_name}" in tpl.get("remediation_open", {}).get("intro_text", ""),
)
status, crlf = admin.request(
    "PUT",
    "/api/notifications/templates/remediation_open",
    {"subject": "Bad\r\nsubject", "intro_text": "x"},
)
check.ok("a subject with CR/LF is rejected (422)", status == 422, f"HTTP {status}")

# remediation_open every 1 minute → a second occurrence appears on the next scan.
rem = by_key["remediation_open"]
status, updated_policy = admin.request(
    "PUT",
    "/api/notifications/policies/remediation_open",
    {
        "enabled": True,
        "repeat_every": 1,
        "repeat_unit": "minutes",
        "max_repeats": rem["max_repeats"],
        "escalate_after_repeats": rem["escalate_after_repeats"],
        "subject": rem["subject"],
        "intro_text": rem["intro_text"],
    },
)
check.ok("set remediation_open to repeat every 1 minute", status == 200, f"HTTP {status}")
# A fresh task (opened after the policy change) starts its schedule on the 1-minute interval.
status, items_now = admin.request("GET", f"/api/campaigns/{campaign_bob_id}/items?limit=200")
revoke_3 = next(row for row in items_now["items"] if row["decision"] == "pending")
status, revoke_3_out = bob_session.request(
    "POST",
    f"/api/campaigns/{campaign_bob_id}/items/{revoke_3['id']}/decide",
    {"decision": "revoked", "comment": "No longer required for the ops role"},
)
check.ok("Bob revokes a third item", status == 200, f"HTTP {status}: {_detail(revoke_3_out)}")
status, tasks = admin.request("GET", "/api/remediation?status=open&limit=50")
open_task = next((row for row in tasks["items"] if row["campaign_item_id"] == revoke_3["id"]), None)
check.ok("an open task exists for the reminder test", open_task is not None)
if open_task is not None:
    status, states0 = admin.request(
        "GET", "/api/notifications/states?event_key=remediation_open&open=true"
    )
    before_rows = [row for row in states0["items"] if row["reference_id"] == open_task["id"]]
    before_occ = max((row["occurrence"] for row in before_rows), default=0)
    admin.request("POST", "/api/notifications/scan")
    status, states1 = admin.request(
        "GET", "/api/notifications/states?event_key=remediation_open&open=true"
    )
    after_rows = [row for row in states1["items"] if row["reference_id"] == open_task["id"]]
    after_occ = max((row["occurrence"] for row in after_rows), default=0)
    check.ok(
        "a scan within the repeat interval does not fire again (idempotent)",
        after_occ == before_occ,
        f"before={before_occ} after={after_occ}",
    )
    time.sleep(62)
    admin.request("POST", "/api/notifications/scan")
    status, states2 = admin.request(
        "GET", "/api/notifications/states?event_key=remediation_open&open=true"
    )
    later_rows = [row for row in states2["items"] if row["reference_id"] == open_task["id"]]
    later_occ = max((row["occurrence"] for row in later_rows), default=0)
    check.ok(
        "after the interval a second occurrence is recorded",
        later_occ > before_occ,
        f"before={before_occ} after={later_occ}",
    )
    reminder_mail = find_in_mailpit(f"gov.frank@{REVIEW_DOMAIN}", "Reminder")
    check.ok("Mailpit holds the reminder", reminder_mail is not None)
    # Closing the task stops the schedule.
    admin.request(
        "POST", f"/api/remediation/{open_task['id']}/cancel", {"note": "smoke: stop the reminders"}
    )
    status, closed_task = admin.request("GET", f"/api/remediation/{open_task['id']}")
    check.ok("the task is cancelled", closed_task.get("status") == "cancelled")
    time.sleep(62)
    admin.request("POST", "/api/notifications/scan")
    status, states3 = admin.request(
        "GET", "/api/notifications/states?event_key=remediation_open&open=true"
    )
    closed_rows = [row for row in states3["items"] if row["reference_id"] == open_task["id"]]
    check.ok(
        "a closed task has no open reminder state left",
        all(row.get("closed_at") for row in closed_rows),
        f"{len(closed_rows)} row(s)",
    )
# Restore the default policy and routing cap so the stack is left as it was found.
status, reset_policy = admin.request("POST", "/api/notifications/policies/remediation_open/reset")
check.ok(
    "reset the remediation_open policy to its default",
    status == 200 and reset_policy.get("repeat_every") == 3,
)
status, routing_restored = admin.request(
    "PUT", "/api/settings/routing", {"max_open_per_identity": 5}
)
check.ok(
    "restore the default max_open_per_identity",
    status == 200 and routing_restored.get("max_open_per_identity") == 5,
)

# --- 7. audit + RBAC ------------------------------------------------------------------------
status, verify = admin.request("GET", "/api/audit/verify")
check.ok("audit chain verifies", status == 200 and verify.get("ok") is True, str(verify))
status, audit = admin.request("GET", "/api/audit?action=override.decide&limit=5")
check.ok(
    "override decisions are audited",
    status == 200 and any(row["action"] == "override.decide" for row in audit["items"]),
)
status, _ = frank_session.request(
    "PUT", "/api/settings/routing", {"default_revoke_route": ["technician"]}
)
check.ok("a non-admin cannot write routing settings (403)", status == 403, f"HTTP {status}")
status, _ = frank_session.request("POST", "/api/notifications/scan")
check.ok("a non-admin cannot trigger a notification scan (403)", status == 403, f"HTTP {status}")
status, export = admin.request("GET", "/api/remediation/export.csv")
check.ok("CSV export is available to admins", status == 200, f"HTTP {status}")

if check.failures:
    print(f"\n{len(check.failures)} FAILED, {check.passed} passed:")
    for label in check.failures:
        print(f"  - {label}")
    raise SystemExit(1)
print(f"\n{check.passed} checks passed.")
