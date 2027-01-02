#!/usr/bin/env python3
"""Live time-bound access + delegation + bulk smoke test (Phase N).

Boots nothing itself. Run it *inside* the app container after ``smoke.py`` (email assertions
are pending conversion - the Mailpit overlay was removed; see the note below). The
production image has no
``scripts/``):

    docker cp scripts/live_time_bound_smoke.py simplified-iam-n-app:/tmp/live_time_bound_smoke.py
    docker compose exec -e SIA_SMOKE_USERNAME=admin -e SIA_SMOKE_PASSWORD=admin app \\
        /app/.venv/bin/python /tmp/live_time_bound_smoke.py

It seeds one authoritative file source (owner Cara, technician Frank) with Alice (manager),
Bob (worker), Cara, Frank and Grace, then walks the Phase N surface in five sections:

1.  seed — source + CSV upload, logins, entitlements and requestable profiles;
2.  time-bound grant — a near-future ``starts_at`` approves into ``scheduled`` (no grant task),
    ``POST /api/time-bound/run`` opens the grant task and sends ``request_activated``, and a
    second run does **not** re-open it (fire-once);
3.  time-bound revoke — a fulfilled request with a due ``expires_at`` opens one ``remove`` task
    per held entitlement, moves to ``expired`` and sends ``request_expired``;
4.  delegation — Frank delegates to Grace; a technician-routed approval lands on Grace with
    ``delegated_from_identity_id`` set, the preview shows it, Grace decides, cancel re-routes
    to Frank, a new delegation supersedes the active one, RBAC holds;
5.  bulk + evidence — three items (one duplicate) → two created one failed, the stats counters,
    and the audit chain verifies.

Every check asserts an *invariant* (the fired/activated-once state), never an absolute count,
so a warm volume cannot produce false failures (mirrors commit ``6899eed``).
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
import urllib.parse
import urllib.request
from datetime import UTC, datetime, timedelta

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:8095"
MAILPIT = os.environ.get("SIA_MAILPIT_URL", "http://mailpit:8025").rstrip("/")
USERNAME = os.environ.get("SIA_SMOKE_USERNAME", "admin")
PASSWORD = os.environ.get("SIA_SMOKE_PASSWORD", "admin")

PASSWORD_SMOKE = "N-Smoke-Pass-123!"
DOMAIN = "n-smoke.example.com"


def _opener():
    return urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
    )


def _decode(text: str):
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
                return resp.status, _decode(resp.read().decode())
        except urllib.error.HTTPError as exc:
            return exc.code, _decode(exc.read().decode())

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
    if isinstance(body, dict):
        return str(body.get("detail", body))
    return str(body)


def mailpit_messages(limit: int = 200):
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
    deadline = time.monotonic() + timeout
    while True:
        for item in mailpit_messages().get("messages", []):
            to = [entry.get("Address", "") for entry in item.get("To", [])]
            if recipient in to and subject_part in item.get("Subject", ""):
                return item
        if time.monotonic() >= deadline:
            return None
        time.sleep(0.5)


def count_in_mailpit(recipient: str, subject_part: str) -> int:
    return sum(
        1
        for item in mailpit_messages().get("messages", [])
        if recipient in [entry.get("Address", "") for entry in item.get("To", [])]
        and subject_part in item.get("Subject", "")
    )


def make_source(session: Session, name: str) -> dict | None:
    status, existing = session.request("GET", f"/api/sources?q={urllib.parse.quote(name)}&limit=20")
    for row in (existing or {}).get("items", []) if status == 200 else []:
        if row.get("name") == name:
            return row
    payload = {
        "name": name,
        "source_type": "delimited_file",
        "is_authoritative": True,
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


def csv_body(bob_groups: str = "engineering") -> str:
    return (
        "id,name,email,department,manager,groups\n"
        f"1,Alice Manager,alice@{DOMAIN},Engineering,,engineering;admins\n"
        f"2,Bob Worker,bob@{DOMAIN},Engineering,alice@{DOMAIN},{bob_groups}\n"
        f"3,Cara Owner,carol@{DOMAIN},Sales,alice@{DOMAIN},sales\n"
        f"4,Frank Tech,frank@{DOMAIN},Operations,alice@{DOMAIN},ops\n"
        f"5,Grace Auditor,grace@{DOMAIN},Finance,alice@{DOMAIN},finance;n-window;n-delegate;"
        "n-bulk1;n-bulk2;n-bulk3;n-expire\n"
    )


def upload_csv(session: Session, source_id: int, filename: str, body: str) -> dict:
    boundary = "----siannsmoke"
    raw = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        "Content-Type: text/csv\r\n\r\n"
        f"{body}\r\n"
        f"--{boundary}--\r\n"
    ).encode()
    req = urllib.request.Request(
        f"{BASE}/api/sources/{source_id}/upload",
        data=raw,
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
        return {"status": "failed", "error": f"HTTP {exc.code}: {exc.read().decode()[:200]}"}


def identity_by_email(admin: Session, email: str) -> dict | None:
    status, listing = admin.request(
        "GET", f"/api/identities?q={urllib.parse.quote(email)}&limit=20"
    )
    rows = (listing or {}).get("items", []) if status == 200 else []
    for row in rows:
        if row.get("email") == email:
            return row
    return None


def ensure_user(admin: Session, username: str, identity_id: int | None, role: str) -> int | None:
    status, listing = admin.request("GET", "/api/users?q=n-&limit=500")
    rows = listing if status == 200 and isinstance(listing, list) else []
    for row in rows:
        if row.get("username") == username:
            admin.request(
                "PUT",
                f"/api/users/{row['id']}",
                {
                    "password": PASSWORD_SMOKE,
                    "identity_id": identity_id,
                    "role": role,
                    "must_change_password": False,
                    "is_active": True,
                },
            )
            return row["id"]
    status, user = admin.request(
        "POST",
        "/api/users",
        {
            "username": username,
            "email": f"{username}@{DOMAIN}",
            "password": PASSWORD_SMOKE,
            "role": role,
            "must_change_password": False,
            "identity_id": identity_id,
        },
    )
    return user.get("id") if status in (200, 201) else None


def entitlements_of(admin: Session, source_id: int) -> dict[str, dict]:
    status, listing = admin.request("GET", f"/api/entitlements?source_id={source_id}&limit=200")
    rows = (listing or {}).get("items", []) if status == 200 else []
    return {row["name"]: row for row in rows if row.get("source_id") == source_id}


def ensure_profile(
    admin: Session, *, name: str, source_id: int, entitlement_id: int, route: list[str] | None
) -> dict | None:
    status, listing = admin.request(
        "GET", f"/api/access-profiles?q={urllib.parse.quote(name)}&limit=20"
    )
    if isinstance(listing, dict):
        listing = listing.get("items", [])
    for row in listing if status == 200 else []:
        if row.get("name") == name:
            return row
    status, profile = admin.request(
        "POST",
        "/api/access-profiles",
        {
            "name": name,
            "source_id": source_id,
            "entitlement_ids": [entitlement_id],
            "requestable": True,
            "approval_route": route,
        },
    )
    if status not in (200, 201):
        print(f"        (profile {name}: HTTP {status} {_detail(profile)})")
        return None
    return profile


def submit(session: Session, profile_id: int, **extra):
    return session.request("POST", "/api/requests", {"access_profile_id": profile_id, **extra})


def get_request(admin: Session, request_id: int) -> dict:
    return admin.request("GET", f"/api/requests/{request_id}")[1]


def approve_all(admin: Session, request_id: int) -> dict:
    """Bootstrap admin decides every open row (the admin may decide any row)."""
    detail = get_request(admin, request_id)
    for row in detail.get("approvals", []):
        if row.get("status") in ("pending", "locked"):
            status, body = admin.request(
                "POST",
                f"/api/requests/{request_id}/approvals/{row['id']}/decide",
                {"decision": "approved"},
            )
            if status != 200:
                print(f"        (approve {row.get('role')}: HTTP {status} {_detail(body)})")
    return get_request(admin, request_id)


def now_iso(delta: timedelta | None = None) -> str:
    moment = datetime.now(UTC).replace(tzinfo=None)
    if delta is not None:
        moment += delta
    return moment.isoformat()


# ------------------------------------------------------------------------------------------
print(f"Simplified-IAM live time-bound smoke test → {BASE} (Mailpit {MAILPIT})")
admin = Session()
check.ok("bootstrap admin login", admin.login(USERNAME, PASSWORD))

# --- 1. seed ------------------------------------------------------------------------------
mailpit_delete_all()
source = make_source(admin, "N time-bound smoke")
check.ok("create authoritative file source", source is not None)
upload = upload_csv(admin, source["id"], "employees.csv", csv_body())
check.ok("upload syncs accounts", upload.get("status") == "success", str(upload.get("error", "")))

alice = identity_by_email(admin, f"alice@{DOMAIN}")
bob = identity_by_email(admin, f"bob@{DOMAIN}")
cara = identity_by_email(admin, f"carol@{DOMAIN}")
frank = identity_by_email(admin, f"frank@{DOMAIN}")
grace = identity_by_email(admin, f"grace@{DOMAIN}")
check.ok(
    "identities Alice, Bob, Cara, Frank and Grace exist", all((alice, bob, cara, frank, grace))
)

status, _ = admin.request(
    "PUT",
    f"/api/sources/{source['id']}",
    {"owner_identity_id": cara["id"], "technician_identity_id": frank["id"]},
)
check.ok("source owner = Cara, technician = Frank", status == 200, f"HTTP {status}")

ents = entitlements_of(admin, source["id"])
missing = [
    n
    for n in ("n-window", "n-delegate", "n-bulk1", "n-bulk2", "n-bulk3", "n-expire")
    if n not in ents
]
check.ok("every scenario group became an entitlement", not missing, f"missing={missing}")

users = {
    "bob": ensure_user(admin, "n-bob", bob["id"], "reviewer"),
    "alice": ensure_user(admin, "n-alice", alice["id"], "reviewer"),
    "frank": ensure_user(admin, "n-frank", frank["id"], "reviewer"),
    "grace": ensure_user(admin, "n-grace", grace["id"], "reviewer"),
    "auditor": ensure_user(admin, "n-auditor", None, "auditor"),
    "nolink": ensure_user(admin, "n-nolink", None, "reviewer"),
}
check.ok("logins created for every actor", all(users.values()))
sessions: dict[str, Session] = {}
for name in ("bob", "alice", "frank", "grace", "auditor", "nolink"):
    sessions[name] = Session()
    check.ok(f"login as {name}", sessions[name].login(f"n-{name}", PASSWORD_SMOKE))

# Give Bob headroom (several requests across the scenarios) and pin the default route.
routing = admin.request("GET", "/api/settings/routing")[1]
routing_defaults = {
    k: v
    for k, v in routing.items()
    if k in ("allow_on_behalf", "require_justification", "max_open_per_identity")
}
admin.request(
    "PUT",
    "/api/settings/routing",
    {
        **routing_defaults,
        "allow_on_behalf": True,
        "max_open_per_identity": max(int(routing_defaults.get("max_open_per_identity", 5)), 50),
        "default_approval_route": ["manager", "source_owner"],
        "default_fulfilment_route": ["technician", "administrator"],
        "default_revoke_route": ["technician", "administrator"],
    },
)

P_WINDOW = ensure_profile(
    admin,
    name="N window",
    source_id=source["id"],
    entitlement_id=ents["n-window"]["id"],
    route=["manager"],
)
P_EXPIRE = ensure_profile(
    admin,
    name="N expire",
    source_id=source["id"],
    entitlement_id=ents["n-expire"]["id"],
    route=["manager"],
)
P_DELEGATE = ensure_profile(
    admin,
    name="N delegate",
    source_id=source["id"],
    entitlement_id=ents["n-delegate"]["id"],
    route=["technician"],
)
P_BULK1 = ensure_profile(
    admin,
    name="N bulk A",
    source_id=source["id"],
    entitlement_id=ents["n-bulk1"]["id"],
    route=["manager"],
)
P_BULK2 = ensure_profile(
    admin,
    name="N bulk B",
    source_id=source["id"],
    entitlement_id=ents["n-bulk2"]["id"],
    route=["manager"],
)
check.ok("requestable profiles created", all((P_WINDOW, P_EXPIRE, P_DELEGATE, P_BULK1, P_BULK2)))

# --- 2. time-bound: scheduled grant + fire-once --------------------------------------------
print("\n2. time-bound grant")
status, win_req = submit(
    sessions["bob"],
    P_WINDOW["id"],
    starts_at=now_iso(timedelta(seconds=4)),
    justification="smoke: window",
)
check.ok(
    "Bob submits a near-future window (201)", status == 201, f"HTTP {status} {_detail(win_req)}"
)
win_req = approve_all(admin, win_req["id"])
check.ok(
    "a future starts_at approves into 'scheduled' with no grant task",
    win_req.get("status") == "scheduled" and win_req.get("fulfilment_task_id") is None,
    f"status={win_req.get('status')} task={win_req.get('fulfilment_task_id')}",
)
# A scheduled request is still open: a duplicate for the same profile is refused.
status, dup = submit(
    sessions["bob"], P_WINDOW["id"], justification="smoke: duplicate while scheduled"
)
check.ok(
    "a scheduled request still counts as open (duplicate → 409)",
    status == 409 and "already exists" in _detail(dup),
    f"HTTP {status} {_detail(dup)}",
)
time.sleep(4.5)  # let starts_at become due
status, result = admin.request("POST", "/api/time-bound/run")
check.ok("POST /api/time-bound/run fires", status == 200, f"HTTP {status} {_detail(result)}")
win_req = get_request(admin, win_req["id"])
check.ok(
    "the sweep auto-grants at start (approved + grant task)",
    win_req.get("status") == "approved" and win_req.get("fulfilment_task_id") is not None,
    f"status={win_req.get('status')} task={win_req.get('fulfilment_task_id')}",
)
grant_task_id = win_req.get("fulfilment_task_id")
status, task = admin.request("GET", f"/api/remediation/{grant_task_id}")
check.ok(
    "the grant task is routed to the technician Frank",
    status == 200
    and task.get("kind") == "grant"
    and task.get("assignee_identity_id") == frank["id"],
    f"{task.get('assignee_name')} kind={task.get('kind')}",
)
check.ok(
    "Bob got the request_activated mail",
    find_in_mailpit(f"bob@{DOMAIN}", "Active now:") is not None,
)
activated_before = count_in_mailpit(f"bob@{DOMAIN}", "Active now:")
status, _ = admin.request("POST", "/api/time-bound/run")
win_req = get_request(admin, win_req["id"])
check.ok(
    "a second sweep does not re-open the grant (fire-once)",
    win_req.get("fulfilment_task_id") == grant_task_id
    and count_in_mailpit(f"bob@{DOMAIN}", "Active now:") == activated_before,
    (
        f"task={win_req.get('fulfilment_task_id')} "
        f"activated={count_in_mailpit(f'bob@{DOMAIN}', 'Active now:')}"
    ),
)

# --- 3. time-bound: expiry revoke -----------------------------------------------------------
print("\n3. time-bound revoke")
status, exp_req = submit(
    sessions["bob"],
    P_EXPIRE["id"],
    expires_at=now_iso(timedelta(seconds=60)),
    justification="smoke: expire",
)
check.ok(
    "Bob submits a request with a future expiry (201)",
    status == 201,
    f"HTTP {status} {_detail(exp_req)}",
)
exp_req = approve_all(admin, exp_req["id"])
check.ok(
    "the expiring request approves immediately (no starts_at)",
    exp_req.get("status") == "approved" and exp_req.get("fulfilment_task_id") is not None,
    f"status={exp_req.get('status')}",
)
status, task = sessions["frank"].request(
    "POST", f"/api/remediation/{exp_req['fulfilment_task_id']}/done", {"note": "smoke: granted"}
)
check.ok(
    "Frank fulfils the grant task", status == 200 and task.get("status") == "done", f"HTTP {status}"
)
exp_req = get_request(admin, exp_req["id"])
check.ok(
    "the request closes as fulfilled",
    exp_req.get("status") == "fulfilled",
    f"status={exp_req.get('status')}",
)
# Bob must hold the entitlement for a remove task to open: re-upload with the group added.
upload = upload_csv(
    admin, source["id"], "employees.csv", csv_body(bob_groups="engineering;n-expire")
)
check.ok(
    "re-upload syncs Bob's new group",
    upload.get("status") == "success",
    str(upload.get("error", "")),
)
deadline = datetime.fromisoformat(exp_req["expires_at"])
remaining = max(0.0, (deadline - datetime.now(UTC).replace(tzinfo=None)).total_seconds()) + 1.0
if remaining > 0:
    time.sleep(remaining)
status, _ = admin.request("POST", "/api/time-bound/run")
exp_req = get_request(admin, exp_req["id"])
check.ok(
    "the sweep auto-revokes at expiry (expired)",
    exp_req.get("status") == "expired",
    f"status={exp_req.get('status')}",
)
status, listing = admin.request("GET", "/api/remediation?kind=remove&limit=200")
remove_tasks = [
    t
    for t in listing.get("items", [])
    if t.get("identity_id") == bob["id"] and t.get("entitlement_id") == ents["n-expire"]["id"]
]
check.ok(
    "one remove task per held entitlement is opened",
    len(remove_tasks) >= 1,
    f"{len(remove_tasks)} remove task(s)",
)
check.ok(
    "Bob got the request_expired mail",
    find_in_mailpit(f"bob@{DOMAIN}", "Expired:") is not None,
)

# --- 4. delegation -------------------------------------------------------------------------
print("\n4. delegation")
status, delg = sessions["frank"].request(
    "POST",
    "/api/delegations",
    {
        "delegate_identity_id": grace["id"],
        "starts_at": now_iso(),
        "ends_at": now_iso(timedelta(hours=1)),
        "reason": "vacation",
    },
)
check.ok(
    "Frank delegates his approvals to Grace",
    status == 201
    and delg.get("status") == "active"
    and delg.get("delegator_identity_id") == frank["id"],
    f"HTTP {status} {_detail(delg)}",
)
delg_id = delg["id"]
status, preview = admin.request(
    "GET", f"/api/requests/routing?access_profile_id={P_DELEGATE['id']}&identity_id={bob['id']}"
)
step = preview.get("steps", [{}])[0] if status == 200 else {}
check.ok(
    "the routing preview shows the delegate",
    status == 200
    and step.get("assignee_identity_id") == grace["id"]
    and step.get("delegated_from_identity_id") == frank["id"],
    (
        f"assignee={step.get('assignee_identity_id')} "
        f"delegated_from={step.get('delegated_from_identity_id')}"
    ),
)
status, delg_req = submit(sessions["bob"], P_DELEGATE["id"], justification="smoke: delegated")
check.ok(
    "Bob requests the technician-routed profile (201)",
    status == 201,
    f"HTTP {status} {_detail(delg_req)}",
)
row = delg_req.get("approvals", [{}])[0] if status == 201 else {}
check.ok(
    "the approval row is assigned to Grace, acting for Frank",
    row.get("assignee_identity_id") == grace["id"]
    and row.get("delegated_from_identity_id") == frank["id"]
    and row.get("delegated_from_name") == "Frank Tech",
    f"assignee={row.get('assignee_identity_id')} delegated_from={row.get('delegated_from_name')}",
)
status, decided = sessions["grace"].request(
    "POST", f"/api/requests/{delg_req['id']}/approvals/{row['id']}/decide", {"decision": "approved"}
)
check.ok("the delegate Grace decides", status == 200, f"HTTP {status} {_detail(decided)}")
status, body = sessions["frank"].request("DELETE", f"/api/delegations/{delg_id}")
check.ok(
    "Frank cancels his delegation",
    status == 200 and body.get("status") == "cancelled",
    f"HTTP {status} {_detail(body)}",
)
status, back_req = submit(sessions["alice"], P_DELEGATE["id"], justification="smoke: back to frank")
back_row = back_req.get("approvals", [{}])[0] if status == 201 else {}
check.ok(
    "after cancel a new request routes back to Frank",
    status == 201
    and back_row.get("assignee_identity_id") == frank["id"]
    and back_row.get("delegated_from_identity_id") is None,
    f"assignee={back_row.get('assignee_identity_id')}",
)
# Supersede: a new active delegation ends the current active one.
status, _ = sessions["frank"].request(
    "POST",
    "/api/delegations",
    {
        "delegate_identity_id": grace["id"],
        "starts_at": now_iso(),
        "ends_at": now_iso(timedelta(hours=1)),
        "reason": "week one",
    },
)
check.ok("Frank creates a first active delegation", status == 201, f"HTTP {status}")
status, second = sessions["frank"].request(
    "POST",
    "/api/delegations",
    {
        "delegate_identity_id": cara["id"],
        "starts_at": now_iso(),
        "ends_at": now_iso(timedelta(hours=1)),
        "reason": "week two",
    },
)
status, listing = admin.request(
    "GET", f"/api/delegations?delegator={frank['id']}&active_only=true&limit=50"
)
active_rows = [d for d in listing.get("items", []) if d.get("status") == "active"]
check.ok(
    "a new delegation supersedes the prior active one (exactly one active)",
    status == 200 and len(active_rows) == 1 and active_rows[0]["id"] == second["id"],
    f"{len(active_rows)} active",
)
status, body = sessions["bob"].request(
    "POST",
    "/api/delegations",
    {
        "delegator_identity_id": frank["id"],
        "delegate_identity_id": grace["id"],
        "starts_at": now_iso(),
        "ends_at": now_iso(timedelta(hours=1)),
        "reason": "not me",
    },
)
check.ok(
    "a non-admin cannot delegate for another (403)", status == 403, f"HTTP {status} {_detail(body)}"
)
status, body = sessions["bob"].request(
    "POST",
    "/api/delegations",
    {
        "delegate_identity_id": alice["id"],
        "starts_at": now_iso(),
        "ends_at": now_iso(timedelta(hours=1)),
        "reason": "myself",
    },
)
check.ok(
    "a non-admin may delegate their own approvals (201)",
    status == 201,
    f"HTTP {status} {_detail(body)}",
)
status, listing = sessions["auditor"].request("GET", "/api/delegations?limit=200")
check.ok("the auditor reads delegations", status == 200, f"HTTP {status}")
status, body = sessions["auditor"].request(
    "POST",
    "/api/delegations",
    {
        "delegate_identity_id": grace["id"],
        "starts_at": now_iso(),
        "ends_at": now_iso(timedelta(hours=1)),
        "reason": "read only",
    },
)
check.ok("the auditor cannot write a delegation (403)", status == 403, f"HTTP {status}")

# --- 5. bulk + evidence ---------------------------------------------------------------------
print("\n5. bulk + evidence")
status, bulk = sessions["bob"].request(
    "POST",
    "/api/requests/bulk",
    {
        "items": [
            {"access_profile_id": P_BULK1["id"], "justification": "bulk a"},
            {"access_profile_id": P_BULK2["id"], "justification": "bulk b"},
            {"access_profile_id": P_BULK1["id"], "justification": "bulk a duplicate"},
        ]
    },
)
check.ok(
    "bulk: 2 created, 1 failed (duplicate)",
    status == 201
    and len(bulk.get("created", [])) == 2
    and len(bulk.get("failed", [])) == 1
    and bulk["failed"][0]["index"] == 2,
    f"created={len(bulk.get('created', []))} failed={bulk.get('failed', [])}",
)
check.ok(
    "the failed bulk item carries its code",
    bulk.get("failed", [{}])[0].get("code") == "duplicate_open_request",
    str(bulk.get("failed")),
)
status, stats = admin.request("GET", "/api/requests/stats")
check.ok(
    "stats exposes the new scheduled + expiring_30d counters",
    status == 200 and "scheduled" in stats and "expiring_30d" in stats,
    str({k: stats.get(k) for k in ("scheduled", "expiring_30d")}),
)
status, verify = admin.request("GET", "/api/audit/verify")
check.ok("audit chain verifies", status == 200 and verify.get("ok") is True, str(verify))
status, audit = admin.request("GET", "/api/audit?action=delegation.create&limit=50")
check.ok(
    "delegation.create audited",
    status == 200 and any(r["action"] == "delegation.create" for r in audit.get("items", [])),
)

# restore routing so a later run starts clean
admin.request("PUT", "/api/settings/routing", routing_defaults)

if check.failures:
    print(f"\n{len(check.failures)} FAILED, {check.passed} passed:")
    for label in check.failures:
        print(f"  - {label}")
    raise SystemExit(1)
print(f"\n{check.passed} checks passed.")
