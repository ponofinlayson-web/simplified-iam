#!/usr/bin/env python3
"""Live access-request smoke test against a running Simplified-IAM (Phase H2).

Boots nothing itself. The production image does not contain ``scripts/``, so copy the script
in and run it with the app interpreter (email assertions are pending conversion - the
Mailpit overlay was removed; see the note below):

    docker cp scripts/live_requests_smoke.py simplified-iam-app:/tmp/live_requests_smoke.py
    docker compose -f docker-compose.yml exec app \\
        /app/.venv/bin/python /tmp/live_requests_smoke.py

It walks the whole Phase H2 surface, 60+ checks in 8 sections (about four minutes, two of
which are real one-minute waits for the reminder clock):

1.  seed — an authoritative file source (owner Cara, technician Frank) with a group per
    scenario, a second source for the admin self-approval case, logins for Bob (user), Alice
    (manager, user), Cara (user), Frank (technician, user), Ivy (admin linked to an identity),
    a second admin, an auditor and an unlinked user;
2.  submit — self, on behalf of a report, on behalf of a non-report → 403, auditor → 403,
    unlinked → 400, unrequestable → 400, duplicate → 409, already-holds → 409, cap → 400
    (and only *open* requests count), the default route is manager → source owner, the route
    follows *whose access it is* (Ivy's manager is Cara, Bob's is Alice), a requester who is
    also an approver is locked, the preview agrees with the created request;
3.  rules — ``allow_on_behalf`` off → 403 for a manager, still allowed for admins;
    ``require_justification`` → 400 without, 201 with; a privileged profile always needs one
    and never accepts an empty route;
4.  grant — the approved request waits for the technician (Frank) with a mail + deep link and
    a named checklist; Bob cannot mark it done; Frank can; the request closes as fulfilled;
5.  reassign — every target role, recipient/requester → 400, nobody-matches → 400, back to
    the manager puts it in Alice's queue again; a decided row → 409;
6.  self-approval — Ivy (admin, source owner) requests for herself: her owner row is locked
    and an override request exists from submit time; she cannot decide the locked row, nor
    approve her own override; the bootstrap admin approves the override and decides the row;
    the decision carries ``override_id``; a second admin cannot approve an already-decided
    override (409);
7.  reminders — both request policies set to one minute: the policy schedule reminds the
    approver and the technician (occurrence 1), a profile override of three days suppresses
    the reminder, a closed approval gets no second occurrence while the open task does;
    the policies are restored afterwards;
8.  reject + cancel + evidence — a rejection needs a comment (400), rejects the request,
    a cancelled request cannot be decided (409), stats KPIs, CSV columns, RBAC (auditor
    reads, user cannot), audit chain verifies.
"""
# PENDING MOCK REMOVAL: this script still asserts email delivery via the local Mailpit sink,
# which was removed with the email mock (see CHANGELOG, Unreleased). Convert its assertions to
# dev_sink=outbox_only (or the real inbox) when this feature's real email path is confirmed.

from __future__ import annotations

import atexit
import contextlib
import csv
import http.cookiejar
import io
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
DOMAIN = "h2-smoke.example.com"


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


def mailpit_message(message_id: str) -> dict:
    req = urllib.request.Request(
        f"{MAILPIT}/api/v1/message/{message_id}", headers={"Accept": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode())


def find_in_mailpit(
    recipient: str, subject_part: str, timeout: float = 45.0, *, contains: str = ""
):
    """Poll Mailpit for a message to ``recipient`` whose subject contains ``subject_part``.

    ``contains`` narrows to a message whose text body includes it (the deep link of one task,
    when several open tasks mail the same person)."""
    deadline = time.monotonic() + timeout
    while True:
        for item in mailpit_messages().get("messages", []):
            to = [entry.get("Address", "") for entry in item.get("To", [])]
            if (not recipient or recipient in to) and subject_part in item.get("Subject", ""):
                if contains and contains not in (mailpit_message(item["ID"]).get("Text") or ""):
                    continue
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


def wait_for_count(recipient: str, subject_part: str, minimum: int, timeout: float = 60.0) -> int:
    """Poll until at least ``minimum`` messages match; returns the count seen."""
    deadline = time.monotonic() + timeout
    count = 0
    while True:
        count = count_in_mailpit(recipient, subject_part)
        if count >= minimum or time.monotonic() >= deadline:
            return count
        time.sleep(1.0)


def upload_csv(session: Session, source_id: int, filename: str, csv_body: str) -> dict:
    boundary = "----siah2smoke"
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


def make_source(session: Session, name: str) -> dict | None:
    """Create (or reuse) an authoritative file source — names are unique, so re-runs are safe."""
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


EMPLOYEES_CSV = (
    "id,name,email,department,manager,groups\n"
    f"1,Alice Manager,alice@{DOMAIN},Engineering,,engineering;admins\n"
    f"2,Bob Worker,bob@{DOMAIN},Engineering,alice@{DOMAIN},engineering\n"
    f"3,Cara Owner,carol@{DOMAIN},Sales,alice@{DOMAIN},sales\n"
    f"4,Dave Loner,dave@{DOMAIN},Sales,,devs\n"
    f"5,Frank Tech,frank@{DOMAIN},Operations,alice@{DOMAIN},ops\n"
    f"6,Ivy Admin,ivy@{DOMAIN},Platform,carol@{DOMAIN},platform\n"
    f"7,Grace Auditor,grace@{DOMAIN},Finance,alice@{DOMAIN},finance\n"
)
SECOND_CSV = (
    "id,name,email,department,manager,groups\n"
    f"1,Alice Manager,alice@{DOMAIN},Engineering,,engineering;admins\n"
    f"2,Bob Worker,bob@{DOMAIN},Engineering,alice@{DOMAIN},engineering\n"
    f"3,Cara Owner,carol@{DOMAIN},Sales,alice@{DOMAIN},sales\n"
    f"4,Dave Loner,dave@{DOMAIN},Sales,,devs\n"
    f"5,Frank Tech,frank@{DOMAIN},Operations,alice@{DOMAIN},ops\n"
    f"6,Ivy Admin,ivy@{DOMAIN},Platform,carol@{DOMAIN},platform;biz-apps\n"
    f"7,Grace Auditor,grace@{DOMAIN},Finance,alice@{DOMAIN},finance\n"
)
# Every scenario gets its own group so "already holds" and "duplicate" never bite.
SCENARIO_GROUPS = [
    "scn-mgr",
    "scn-cap",
    "scn-cap3",
    "scn-holds",
    "scn-rules",
    "scn-ob1",
    "scn-ob2",
    "scn-just",
    "scn-priv",
    "scn-grant",
    "scn-reassign",
    "scn-ob-target",
    "scn-rem",
    "scn-rem-override",
    "scn-reject",
    "scn-cancel",
    "scn-route",
    "scn-decided",
    "scn-rem-task",
    "scn-detect",
    "scn-handover",
    "scn-ownerless",
]
SECOND_GROUPS = ["scn-self", "scn-b-rel", "scn-b-selfsvc", "scn-b-rem", "scn-b-deny"]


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
    """Create (or reuse) a login linked to an identity; returns the user id."""
    status, listing = admin.request("GET", "/api/users?q=h2-&limit=500")
    rows = listing if status == 200 and isinstance(listing, list) else []
    for row in rows:
        if row.get("username") == username:
            # Reused from an earlier run: make sure the password and link are the smoke's.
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
    admin: Session,
    *,
    name: str,
    source_id: int,
    entitlement_id: int,
    route: list[str] | None,
    reminder_policy: dict | None = None,
    requestable: bool = True,
) -> dict | None:
    """Create (or update) an access profile with one entitlement — re-runs are safe."""
    status, listing = admin.request(
        "GET", f"/api/access-profiles?q={urllib.parse.quote(name)}&limit=20"
    )
    # The access-profile list is a bare list (Phase A shape); other lists are {items, total}.
    if isinstance(listing, dict):
        listing = listing.get("items", [])
    for row in listing if status == 200 else []:
        if row.get("name") == name:
            return row
    payload: dict = {
        "name": name,
        "source_id": source_id,
        "entitlement_ids": [entitlement_id],
        "requestable": requestable,
        "approval_route": route,
    }
    if reminder_policy is not None:
        payload["reminder_policy"] = reminder_policy
    status, profile = admin.request("POST", "/api/access-profiles", payload)
    if status not in (200, 201):
        print(f"        (profile {name}: HTTP {status} {_detail(profile)})")
        return None
    return profile


def submit(session: Session, profile_id: int, identity_id: int | None = None, **extra):
    payload = {"access_profile_id": profile_id, **extra}
    if identity_id is not None:
        payload["identity_id"] = identity_id
    return session.request("POST", "/api/requests", payload)


def get_request(admin: Session, request_id: int) -> dict:
    return admin.request("GET", f"/api/requests/{request_id}")[1]


def row_by_role(request: dict, role: str) -> dict:
    return next(row for row in request["approvals"] if row["role"] == role)


def pending_row(session: Session, request_id: int) -> dict | None:
    status, listing = session.request("GET", "/api/requests/approvals/pending?limit=200")
    for row in (listing or {}).get("items", []) if status == 200 else []:
        if row["request_id"] == request_id:
            return row
    return None


def decide(
    session: Session, request_id: int, approval_id: int, decision: str, comment: str | None = None
):
    payload = {"decision": decision}
    if comment is not None:
        payload["comment"] = comment
    return session.request(
        "POST", f"/api/requests/{request_id}/approvals/{approval_id}/decide", payload
    )


def approve_all(admin: Session, request: dict, *, session_for=None) -> dict:
    """Every open row approved by the bootstrap admin (who may decide any row)."""
    actor = session_for or admin
    for row in request["approvals"]:
        if row["status"] in ("pending", "locked"):
            status, body = decide(actor, request["id"], row["id"], "approved", "smoke: approved")
            if status != 200:
                print(f"        (approve {row['role']}: HTTP {status} {_detail(body)})")
    return get_request(admin, request["id"])


print(f"Simplified-IAM live access-request smoke test → {BASE} (Mailpit {MAILPIT})")
admin = Session()
check.ok("bootstrap admin login", admin.login(USERNAME, PASSWORD))

# --- 1. seed -------------------------------------------------------------------------------------
mailpit_delete_all()
source_a = make_source(admin, "H2 smoke employees")
check.ok("create authoritative file source A", source_a is not None)
groups_csv = ";".join(SCENARIO_GROUPS)
rows = [line for line in EMPLOYEES_CSV.splitlines()]
# Nobody holds the scenario groups yet: append them to nobody (a group exists once any account
# names it), so Grace carries them all for the upload and nobody else does.
rows[-1] = rows[-1] + f";{groups_csv}"
upload = upload_csv(admin, source_a["id"], "employees.csv", "\n".join(rows) + "\n")
check.ok("upload A syncs accounts", upload.get("status") == "success", str(upload.get("error", "")))

source_b = make_source(admin, "H2 smoke platform")
check.ok("create authoritative file source B", source_b is not None)
rows_b = SECOND_CSV.splitlines()
rows_b[-1] = rows_b[-1] + ";" + ";".join(SECOND_GROUPS)
upload = upload_csv(admin, source_b["id"], "second.csv", "\n".join(rows_b) + "\n")
check.ok("upload B syncs accounts", upload.get("status") == "success", str(upload.get("error", "")))

alice = identity_by_email(admin, f"alice@{DOMAIN}")
bob = identity_by_email(admin, f"bob@{DOMAIN}")
cara = identity_by_email(admin, f"carol@{DOMAIN}")
dave = identity_by_email(admin, f"dave@{DOMAIN}")
frank = identity_by_email(admin, f"frank@{DOMAIN}")
grace = identity_by_email(admin, f"grace@{DOMAIN}")
ivy = identity_by_email(admin, f"ivy@{DOMAIN}")
check.ok(
    "identities Alice, Bob, Cara, Dave, Frank and Ivy exist",
    all((alice, bob, cara, dave, frank, ivy)),
)

status, updated = admin.request(
    "PUT",
    f"/api/sources/{source_a['id']}",
    {"owner_identity_id": cara["id"], "technician_identity_id": frank["id"]},
)
check.ok("source A owner = Cara, technician = Frank", status == 200, f"HTTP {status}")
status, updated = admin.request(
    "PUT", f"/api/sources/{source_b['id']}", {"owner_identity_id": ivy["id"]}
)
check.ok("source B owner = Ivy", status == 200, f"HTTP {status}")

ents_a = entitlements_of(admin, source_a["id"])
ents_b = entitlements_of(admin, source_b["id"])
missing = [name for name in SCENARIO_GROUPS if name not in ents_a] + [
    name for name in SECOND_GROUPS if name not in ents_b
]
check.ok("every scenario group became an entitlement", not missing, f"missing={missing}")

users = {
    "bob": ensure_user(admin, "h2-bob", bob["id"], "reviewer"),
    "alice": ensure_user(admin, "h2-alice", alice["id"], "reviewer"),
    "cara": ensure_user(admin, "h2-cara", cara["id"], "reviewer"),
    "frank": ensure_user(admin, "h2-frank", frank["id"], "reviewer"),
    "ivy": ensure_user(admin, "h2-ivy", ivy["id"], "admin"),
    "admin2": ensure_user(admin, "h2-admin2", None, "admin"),
    "auditor": ensure_user(admin, "h2-auditor", None, "auditor"),
    "nolink": ensure_user(admin, "h2-nolink", None, "reviewer"),
    "grace": ensure_user(admin, "h2-grace", grace["id"], "reviewer"),
}
check.ok("logins created for every actor", all(users.values()))
sessions: dict[str, Session] = {}
for name, password in (
    ("bob", "h2-bob"),
    ("alice", "h2-alice"),
    ("cara", "h2-cara"),
    ("frank", "h2-frank"),
    ("ivy", "h2-ivy"),
    ("admin2", "h2-admin2"),
    ("auditor", "h2-auditor"),
    ("nolink", "h2-nolink"),
    ("grace", "h2-grace"),
):
    sessions[name] = Session()
    check.ok(f"login as {name}", sessions[name].login(password, PASSWORD_SMOKE))

profiles: dict[str, dict] = {}


def profile(key: str, group: str, route: list[str] | None, **kwargs) -> dict:
    source = source_b if group.startswith("scn-b-") or group == "scn-self" else source_a
    ents = ents_b if source is source_b else ents_a
    made = ensure_profile(
        admin,
        name=f"H2 {key}",
        source_id=source["id"],
        entitlement_id=ents[group]["id"],
        route=route,
        **kwargs,
    )
    profiles[key] = made
    return made


P_MGR = profile("mgr", "scn-mgr", ["manager"])
P_CAP = profile("cap", "scn-cap", ["manager"])
P_CAP3 = profile("cap3", "scn-cap3", ["manager"])
P_HOLDS = profile("holds", "scn-holds", ["manager"])
P_RULES = profile("rules", "scn-rules", ["manager"])
P_OB1 = profile("ob1", "scn-ob1", ["manager"])
P_OB2 = profile("ob2", "scn-ob2", ["manager"])
P_JUST = profile("just", "scn-just", ["manager"])
P_PRIV = profile("priv", "scn-priv", ["manager"])
P_GRANT = profile("grant", "scn-grant", ["manager"])
P_REASSIGN = profile("reassign", "scn-reassign", ["manager", "source_owner"])
P_OB_TARGET = profile("ob-target", "scn-ob-target", ["manager"])
P_REM = profile("rem", "scn-rem", ["manager"])
P_REM_OVERRIDE = profile(
    "rem-override",
    "scn-rem-override",
    ["manager"],
    reminder_policy={"repeat_every": 3, "repeat_unit": "days"},
)
P_REJECT = profile("reject", "scn-reject", ["manager"])
P_CANCEL = profile("cancel", "scn-cancel", ["manager"])
P_ROUTE = profile("route", "scn-route", None)
P_DECIDED = profile("decided", "scn-decided", ["manager"])
P_REM_TASK = profile("rem-task", "scn-rem-task", ["manager"])
P_SELF = profile("self", "scn-self", ["manager", "source_owner"])
P_DETECT = profile("detect", "scn-detect", ["manager"])
P_B_REL = profile("b-rel", "scn-b-rel", ["manager"])
P_B_SELF = profile("b-self", "scn-b-selfsvc", ["manager"])
P_B_DENY = profile("b-deny", "scn-b-deny", ["manager", "source_owner"])
P_HANDOVER = profile("handover", "scn-handover", ["technician"])
P_OWNERLESS = profile("ownerless", "scn-ownerless", ["source_owner"])
check.ok(
    "all scenario profiles created",
    all(profiles.values()),
    str([k for k, v in profiles.items() if not v]),
)

# A failed earlier run leaves open requests behind; cancel them so this run starts clean.
status, leftovers = admin.request("GET", "/api/requests?limit=500")
for old_request in (leftovers or {}).get("items", []) if status == 200 else []:
    if str(old_request.get("profile_name", "")).startswith("H2 ") and old_request["status"] in (
        "pending",
        "pending_override",
        "approved",
    ):
        admin.request(
            "POST", f"/api/requests/{old_request['id']}/cancel", {"comment": "smoke reset"}
        )

# --- 2. submit -----------------------------------------------------------------------------------
print("\n1. submit")
status, bob_req = submit(sessions["bob"], P_MGR["id"])
check.ok(
    "Bob requests a profile for himself (201)",
    status == 201 and bob_req.get("status") == "pending",
    f"HTTP {status} {_detail(bob_req)}",
)
check.ok(
    "route is [manager] with Alice as assignee",
    [r["role"] for r in bob_req.get("approvals", [])] == ["manager"]
    and bob_req["approvals"][0].get("assignee_identity_id") == alice["id"],
    str(bob_req.get("approvals")),
)
check.ok("on_behalf is false for a self request", bob_req.get("on_behalf") is False)

status, body = submit(sessions["bob"], P_CAP["id"], identity_id=dave["id"])
check.ok(
    "Bob on behalf of Dave (not his report) → 403", status == 403, f"HTTP {status} {_detail(body)}"
)

status, body = submit(sessions["auditor"], P_CAP["id"])
check.ok(
    "an auditor is read-only: cannot submit (403)", status == 403, f"HTTP {status} {_detail(body)}"
)

status, body = submit(sessions["nolink"], P_CAP["id"])
check.ok(
    "an unlinked login cannot request for itself (400)",
    status == 400,
    f"HTTP {status} {_detail(body)}",
)

status, _ = admin.request("PUT", f"/api/access-profiles/{P_CAP3['id']}", {"requestable": False})
status, body = submit(sessions["bob"], P_CAP3["id"])
check.ok("an unrequestable profile → 400", status == 400, f"HTTP {status} {_detail(body)}")
admin.request("PUT", f"/api/access-profiles/{P_CAP3['id']}", {"requestable": True})

status, body = submit(sessions["bob"], P_MGR["id"])
check.ok("a duplicate open request → 409", status == 409, f"HTTP {status} {_detail(body)}")

# "Already holds": give Bob scn-holds through the feed, re-sync, then request it.
rows = EMPLOYEES_CSV.replace(
    f"2,Bob Worker,bob@{DOMAIN},Engineering,alice@{DOMAIN},engineering",
    f"2,Bob Worker,bob@{DOMAIN},Engineering,alice@{DOMAIN},engineering;scn-holds",
).splitlines()
rows[-1] = rows[-1] + f";{groups_csv}"
upload_csv(admin, source_a["id"], "employees.csv", "\n".join(rows) + "\n")
status, body = submit(sessions["bob"], P_HOLDS["id"])
check.ok(
    "requesting access already held → 409",
    status == 409 and "already holds" in _detail(body),
    f"HTTP {status} {_detail(body)}",
)
rows = EMPLOYEES_CSV.splitlines()
rows[-1] = rows[-1] + f";{groups_csv}"
upload_csv(admin, source_a["id"], "employees.csv", "\n".join(rows) + "\n")

ROUTING_KEYS = (
    "default_revoke_route",
    "default_approval_route",
    "default_fulfilment_route",
    "default_technician_identity_id",
    "fallback_to_admins",
    "allow_self_review",
    "allow_on_behalf",
    "require_justification",
    "max_open_per_identity",
)
status, routing = admin.request("GET", "/api/settings/routing")
routing_defaults = {k: v for k, v in routing.items() if k in ROUTING_KEYS}


routing_state = dict(routing_defaults)


def set_routing(**changes: object) -> None:
    """PUT is a full replace, so every write sends the whole settings object."""
    routing_state.update(changes)
    status, out = admin.request("PUT", "/api/settings/routing", routing_state)
    if status != 200:
        print(f"        (routing settings PUT {changes}: HTTP {status} {_detail(out)})")


original_policies: dict[str, dict] = {}


def restore_everything() -> None:
    """Undo every setting this smoke touched, even after a failed check or a crash.

    Without it a run that dies in the reminder section leaves a one-minute reminder schedule
    on the demo instance and the scheduler spams every open approver."""
    if routing_state != routing_defaults:
        admin.request("PUT", "/api/settings/routing", routing_defaults)
    for key, original in original_policies.items():
        admin.request(
            "PUT",
            f"/api/notifications/policies/{key}",
            {
                "enabled": original["enabled"],
                "repeat_every": original["repeat_every"],
                "repeat_unit": original["repeat_unit"],
                "max_repeats": original["max_repeats"],
                "escalate_after_repeats": original["escalate_after_repeats"],
                "subject": original["subject"],
                "intro_text": original["intro_text"],
            },
        )


atexit.register(restore_everything)


def reset_routing() -> None:
    """Back to the defaults; the cap keeps its headroom until the footer."""
    set_routing(
        allow_on_behalf=routing_defaults["allow_on_behalf"],
        require_justification=routing_defaults["require_justification"],
        max_open_per_identity=max(int(routing_defaults["max_open_per_identity"]), 50),
    )


# A run that died earlier may have left the cap lowered; start from a known value.
routing_defaults["max_open_per_identity"] = max(int(routing_defaults["max_open_per_identity"]), 5)
set_routing(max_open_per_identity=2)
status, body = submit(sessions["bob"], P_CAP["id"])
check.ok("second open request under the cap → 201", status == 201, f"HTTP {status} {_detail(body)}")
status, body = submit(sessions["bob"], P_CAP3["id"])
check.ok(
    "third open request over the cap → 400",
    status == 400 and "open request" in _detail(body),
    f"HTTP {status} {_detail(body)}",
)
# Cancel the second request (found through Bob's own list) to show the cap counts open rows.
status, mine = sessions["bob"].request("GET", "/api/requests/mine?limit=50")
open_ids = [
    r["id"]
    for r in mine["items"]
    if r["status"] in ("pending", "pending_override") and r["access_profile_id"] == P_CAP["id"]
]
check.ok("Bob's second request is open in /mine", len(open_ids) == 1, str(mine["items"][:1]))
status, body = sessions["bob"].request(
    "POST", f"/api/requests/{open_ids[0]}/cancel", {"comment": "smoke: making room"}
)
check.ok(
    "Bob cancels his own open request",
    status == 200 and body.get("status") == "cancelled",
    f"HTTP {status} {_detail(body)}",
)
status, body = submit(sessions["bob"], P_CAP3["id"])
check.ok(
    "after the cancel the cap counts open requests only → 201",
    status == 201,
    f"HTTP {status} {_detail(body)}",
)
# Bob keeps requesting through the remaining scenarios, so give him headroom, and pin the
# default route so the checks below do not depend on whatever an earlier run left behind.
# The footer restores both.
set_routing(
    max_open_per_identity=50,
    default_approval_route=["manager", "source_owner"],
    default_fulfilment_route=["technician", "administrator"],
)

# The default route, and whose access drives it. Ivy's manager is Cara, Bob's is Alice.
status, preview = admin.request(
    "GET", f"/api/requests/routing?access_profile_id={P_ROUTE['id']}&identity_id={bob['id']}"
)
check.ok(
    "GET /api/requests/routing previews manager → source owner for Bob",
    status == 200
    and preview.get("roles") == ["manager", "source_owner"]
    and preview["steps"][0].get("assignee_identity_id") == alice["id"],
    str(preview),
)
status, ivy_for_bob = submit(
    sessions["ivy"], P_ROUTE["id"], identity_id=bob["id"], justification="smoke: on behalf"
)
check.ok(
    "an admin requests on behalf of Bob (201, on_behalf)",
    status == 201 and ivy_for_bob.get("on_behalf") is True,
    f"HTTP {status} {_detail(ivy_for_bob)}",
)
check.ok(
    "the route follows the recipient: Bob's manager Alice, not Ivy's manager Cara",
    [r["role"] for r in ivy_for_bob.get("approvals", [])] == ["manager", "source_owner"]
    and row_by_role(ivy_for_bob, "manager").get("assignee_identity_id") == alice["id"]
    and row_by_role(ivy_for_bob, "source_owner").get("assignee_identity_id") == cara["id"],
    str(ivy_for_bob.get("approvals")),
)
# A requester who is also an approver is locked (requester ≠ recipient here).
status, alice_for_bob = submit(
    sessions["alice"], P_RULES["id"], identity_id=bob["id"], justification="smoke: for my report"
)
manager_row = row_by_role(alice_for_bob, "manager") if status == 201 else {}
check.ok(
    "Alice on behalf of Bob: her manager row is locked (requester = approver)",
    status == 201
    and alice_for_bob.get("status") == "pending_override"
    and manager_row.get("status") == "locked",
    f"HTTP {status} {manager_row.get('status')} {_detail(alice_for_bob)}",
)

# --- 3. rules: on behalf, justification, privileged -----------------------------------------------
print("\n2. rules")
set_routing(allow_on_behalf=False)
status, body = submit(
    sessions["alice"], P_OB1["id"], identity_id=bob["id"], justification="smoke: for my report"
)
check.ok(
    "allow_on_behalf off: a manager → 403",
    status == 403 and "behalf" in _detail(body),
    f"HTTP {status} {_detail(body)}",
)
status, ivy_ob = submit(
    sessions["ivy"], P_OB2["id"], identity_id=bob["id"], justification="smoke: admin on behalf"
)
check.ok(
    "allow_on_behalf off: an admin still may (201)",
    status == 201,
    f"HTTP {status} {_detail(ivy_ob)}",
)
set_routing(require_justification=True)
status, body = submit(sessions["bob"], P_JUST["id"])
check.ok(
    "require_justification: no justification → 400",
    status == 400 and "justification" in _detail(body).lower(),
    f"HTTP {status} {_detail(body)}",
)
status, body = submit(sessions["bob"], P_JUST["id"], justification="smoke: justified")
check.ok(
    "require_justification: with a justification → 201",
    status == 201 and body.get("justification") == "smoke: justified",
    f"HTTP {status}",
)
reset_routing()

status, _ = admin.request(
    "PUT", f"/api/entitlements/{ents_a['scn-priv']['id']}", {"is_privileged": True}
)
status, body = admin.request("PUT", f"/api/access-profiles/{P_PRIV['id']}", {"approval_route": []})
check.ok(
    "a privileged profile rejects an empty route (400)",
    status == 400,
    f"HTTP {status} {_detail(body)}",
)
status, body = submit(sessions["bob"], P_PRIV["id"])
check.ok(
    "a privileged profile needs a justification even when not required (400)",
    status == 400,
    f"HTTP {status} {_detail(body)}",
)
status, body = submit(sessions["bob"], P_PRIV["id"], justification="smoke: privileged, justified")
check.ok(
    "privileged request with a justification → 201", status == 201, f"HTTP {status} {_detail(body)}"
)

# --- 4. grant tasks ------------------------------------------------------------------------------
print("\n3. grant")
status, grant_req = submit(sessions["bob"], P_GRANT["id"])
check.ok(
    "Bob requests the grant profile (201)", status == 201, f"HTTP {status} {_detail(grant_req)}"
)
grant_req = approve_all(admin, grant_req, session_for=sessions["alice"])
check.ok(
    "approved by the manager → pending_fulfilment with a task",
    grant_req.get("status") == "approved" and grant_req.get("fulfilment_task_id") is not None,
    f"status={grant_req.get('status')}",
)
task_id = grant_req.get("fulfilment_task_id")
status, task = admin.request("GET", f"/api/remediation/{task_id}")
check.ok(
    "the task is routed to Frank (source A technician)",
    status == 200
    and task.get("assignee_identity_id") == frank["id"]
    and task.get("kind") == "grant",
    f"{task.get('assignee_name')} kind={task.get('kind')}",
)
status, my_tasks = sessions["frank"].request("GET", "/api/remediation/my")
check.ok(
    "the task is in Frank's queue",
    status == 200 and any(t["id"] == task_id for t in (my_tasks or {}).get("tasks", [])),
    str([t.get("id") for t in (my_tasks or {}).get("tasks", [])]),
)
check.ok(
    "the request carries the entitlement checklist",
    bool(grant_req.get("fulfilment_checklist"))
    and all(step.get("name") == "scn-grant" for step in grant_req["fulfilment_checklist"]),
    str(grant_req.get("fulfilment_checklist")),
)
status, body = sessions["bob"].request(
    "POST", f"/api/remediation/{task_id}/done", {"note": "smoke: not me"}
)
check.ok(
    "the requester cannot mark the task done (403)", status == 403, f"HTTP {status} {_detail(body)}"
)
status, task = sessions["frank"].request(
    "POST", f"/api/remediation/{task_id}/done", {"note": "smoke: granted"}
)
check.ok(
    "Frank marks the task done", status == 200 and task.get("status") == "done", f"HTTP {status}"
)
grant_req = get_request(admin, grant_req["id"])
check.ok(
    "the request closes as fulfilled",
    grant_req.get("status") == "fulfilled" and grant_req.get("closed_at"),
    f"status={grant_req.get('status')}",
)
mail = find_in_mailpit(
    f"h2-frank@{DOMAIN}", "Fulfilment pending", contains=f"/remediation/{task_id}"
)
check.ok("Frank got the fulfilment mail", mail is not None)
if mail:
    body_text = " ".join(
        part for part in [mailpit_message(mail["ID"]).get("Text", "")] if part
    ) or json.dumps(mailpit_message(mail["ID"]))
    check.ok(
        "the fulfilment mail carries the deep link",
        f"/remediation/{task_id}" in body_text,
        body_text[:120],
    )
status, stats = admin.request("GET", "/api/requests/stats")
check.ok(
    "stats: fulfilled_30d counts the closed request", stats.get("fulfilled_30d", 0) >= 1, str(stats)
)

# The same profile, detected by the sync instead of closed by hand.
status, det_req = submit(sessions["bob"], P_DETECT["id"], justification="smoke: detect me")
check.ok(
    "Bob requests the detect profile (201)",
    status == 201 and det_req.get("status") in ("pending", "pending_override"),
    f"HTTP {status} {_detail(det_req)}",
)
det_req = approve_all(admin, det_req)
det_task_id = det_req.get("fulfilment_task_id")
check.ok(
    "approved → a grant task is open (nobody marked it done)",
    det_req.get("status") == "approved" and det_task_id is not None,
    f"status={det_req.get('status')} task={det_task_id}",
)
rows = EMPLOYEES_CSV.replace(
    f"2,Bob Worker,bob@{DOMAIN},Engineering,alice@{DOMAIN},engineering",
    f"2,Bob Worker,bob@{DOMAIN},Engineering,alice@{DOMAIN},engineering;scn-detect",
).splitlines()
rows[-1] = rows[-1] + f";{groups_csv}"
upload_csv(admin, source_a["id"], "employees.csv", "\n".join(rows) + "\n")
status, det_req = admin.request("GET", f"/api/requests/{det_req['id']}")
det_req = det_req or {}
check.ok(
    "the sync sees the grant: task detected, request fulfilled",
    status == 200
    and det_req.get("status") == "fulfilled"
    and (det_req.get("fulfilment_task") or {}).get("status") == "detected"
    and (det_req.get("fulfilment_task") or {}).get("verification") == "granted",
    f"HTTP {status} status={det_req.get('status')}"
    f" task={(det_req.get('fulfilment_task') or {}).get('status')}"
    f" verification={(det_req.get('fulfilment_task') or {}).get('verification')}",
)
check.ok(
    "the timeline records 'verified by sync' then fulfilled",
    [e["event"] for e in det_req.get("timeline", [])][-2:] == ["verified by sync", "fulfilled"],
    str([e["event"] for e in det_req.get("timeline", [])]),
)
rows = EMPLOYEES_CSV.splitlines()
rows[-1] = rows[-1] + f";{groups_csv}"
upload_csv(admin, source_a["id"], "employees.csv", "\n".join(rows) + "\n")

# --- 5. reassign ---------------------------------------------------------------------------------
print("\n4. reassign")
status, re_req = submit(sessions["bob"], P_REASSIGN["id"])
check.ok(
    "Bob requests the reassign profile (201, manager + source owner)",
    status == 201
    and [r["role"] for r in re_req.get("approvals", [])] == ["manager", "source_owner"],
    f"HTTP {status}",
)
rid = re_req["id"]
m_row = row_by_role(re_req, "manager")
s_row = row_by_role(re_req, "source_owner")
status, body = sessions["alice"].request(
    "POST",
    f"/api/requests/{rid}/approvals/{m_row['id']}/reassign",
    {"target_role": "source_owner", "reason": "smoke: to the owner"},
)
check.ok(
    "Alice reassigned her row to the source owner", status == 200, f"HTTP {status} {_detail(body)}"
)
check.ok("Alice's queue no longer has it", pending_row(sessions["alice"], rid) is None)
cara_rows = [
    r
    for r in sessions["cara"].request("GET", "/api/requests/approvals/pending?limit=200")[1][
        "items"
    ]
    if r["request_id"] == rid
]
check.ok(
    "Cara's queue now holds both rows",
    len(cara_rows) == 2 and sorted(r["role"] for r in cara_rows) == ["manager", "source_owner"],
    str([r["role"] for r in cara_rows]),
)
status, body = admin.request(
    "POST",
    f"/api/requests/{rid}/approvals/{m_row['id']}/reassign",
    {"target_role": "technician", "reason": "smoke: to the technician"},
)
moved_row = next(a for a in body.get("approvals", []) if a["id"] == m_row["id"])
check.ok(
    "admin reassigns to the technician (Frank)",
    status == 200
    and moved_row["reassigned"]
    and moved_row["assignee_identity_id"] == frank["id"]
    and moved_row["reassigned_from_identity_id"] == cara["id"],
    f"HTTP {status} {moved_row.get('role')} → {moved_row.get('assignee_name')}",
)
frank_queue = sessions["frank"].request("GET", "/api/requests/approvals/pending?limit=200")[1]
check.ok(
    "the reassigned row is in Frank's approvals queue",
    any(r["request_id"] == rid for r in frank_queue.get("items", [])),
    str(frank_queue.get("items", [])[:200]),
)
status, body = admin.request(
    "POST",
    f"/api/requests/{rid}/approvals/{m_row['id']}/reassign",
    {
        "target_role": "other",
        "target_identity_id": dave["id"],
        "reason": "smoke: to Dave",
    },
)
moved_row = next(a for a in body.get("approvals", []) if a["id"] == m_row["id"])
check.ok(
    "admin reassigns to a named identity (other = Dave)",
    status == 200 and moved_row["reassigned"] and moved_row["assignee_identity_id"] == dave["id"],
    f"HTTP {status} → {moved_row.get('assignee_name')}",
)
status, body = admin.request(
    "POST",
    f"/api/requests/{rid}/approvals/{m_row['id']}/reassign",
    {
        "target_role": "other",
        "target_identity_id": bob["id"],
        "reason": "smoke: to the recipient",
    },
)
check.ok("reassign to the recipient → 400", status == 400, f"HTTP {status} {_detail(body)}")
status, ob_target = submit(
    sessions["ivy"],
    P_OB_TARGET["id"],
    identity_id=cara["id"],
    justification="smoke: on behalf of Cara",
)
check.ok(
    "Ivy requests on behalf of Cara (for the requester check)", status == 201, f"HTTP {status}"
)
ob_rid = ob_target["id"]
ob_mgr = row_by_role(ob_target, "manager")
status, body = admin.request(
    "POST",
    f"/api/requests/{ob_rid}/approvals/{ob_mgr['id']}/reassign",
    {
        "target_role": "other",
        "target_identity_id": cara["id"],
        "reason": "smoke: to the recipient",
    },
)
check.ok(
    "reassign to the recipient (on-behalf) → 400", status == 400, f"HTTP {status} {_detail(body)}"
)
status, body = admin.request(
    "POST",
    f"/api/requests/{ob_rid}/approvals/{ob_mgr['id']}/reassign",
    {
        "target_role": "other",
        "target_identity_id": ivy["id"],
        "reason": "smoke: to the requester",
    },
)
check.ok("reassign to the requester → 400", status == 400, f"HTTP {status} {_detail(body)}")
status, body = admin.request(
    "POST",
    f"/api/requests/{rid}/approvals/{m_row['id']}/reassign",
    {"target_role": "manager", "reason": "smoke: back to the manager"},
)
moved_row = next(a for a in body.get("approvals", []) if a["id"] == m_row["id"])
check.ok(
    "admin reassigns back to the manager",
    status == 200 and moved_row["assignee_identity_id"] == alice["id"],
    f"HTTP {status} → {moved_row.get('assignee_name')}",
)
check.ok("the row is back in Alice's queue", pending_row(sessions["alice"], rid) is not None)
status, b_rel = submit(sessions["ivy"], P_B_REL["id"], justification="smoke: source B")
check.ok(
    "Ivy requests a source-B profile for herself (201)",
    status == 201,
    f"HTTP {status} {_detail(b_rel)}",
)
b_rel_mgr = row_by_role(b_rel, "manager")
# Nobody is a technician once the source and the default both have none → the admin fallback.
source_b_technician = source_b.get("technician_identity_id")
admin.request("PUT", f"/api/sources/{source_b['id']}", {"technician_identity_id": None})
set_routing(default_technician_identity_id=None)
status, body = admin.request(
    "POST",
    f"/api/requests/{b_rel['id']}/approvals/{b_rel_mgr['id']}/reassign",
    {"target_role": "technician", "reason": "smoke: nobody"},
)
check.ok(
    "reassign to a role nobody matches → 400",
    status == 400 and "Nobody matches" in _detail(body),
    f"HTTP {status} {_detail(body)}",
)
admin.request(
    "PUT", f"/api/sources/{source_b['id']}", {"technician_identity_id": source_b_technician}
)
set_routing(default_technician_identity_id=routing_defaults["default_technician_identity_id"])
status, dec_req = submit(sessions["bob"], P_DECIDED["id"])
dec_row = row_by_role(dec_req, "manager")
status, _ = sessions["alice"].request(
    "POST",
    f"/api/requests/{dec_req['id']}/approvals/{dec_row['id']}/decide",
    {"decision": "approved", "comment": "smoke"},
)
status, body = admin.request(
    "POST",
    f"/api/requests/{dec_req['id']}/approvals/{dec_row['id']}/reassign",
    {"target_role": "technician", "reason": "smoke: late"},
)
check.ok("reassigning a decided row → 409", status == 409, f"HTTP {status} {_detail(body)}")

# The brief's hand-over: Frank (technician) cannot take a row, reassigns it to Grace by name.
status, hand_req = submit(sessions["bob"], P_HANDOVER["id"], justification="smoke: hand over")
hand_row = row_by_role(hand_req, "technician") if status == 201 else {}
check.ok(
    "the technician-only route resolves to Frank (201)",
    status == 201 and hand_row.get("assignee_identity_id") == frank["id"],
    f"HTTP {status} → {hand_row.get('assignee_name')}",
)
status, body = sessions["frank"].request(
    "POST",
    f"/api/requests/{hand_req['id']}/approvals/{hand_row['id']}/reassign",
    {
        "target_role": "other",
        "target_identity_id": grace["id"],
        "reason": "smoke: I am on leave",
    },
)
moved = row_by_role(body, "technician") if status == 200 else {}
check.ok(
    "Frank reassigns his row to Grace (other identity, with a reason)",
    status == 200 and moved.get("assignee_identity_id") == grace["id"],
    f"HTTP {status} → {moved.get('assignee_name')}",
)
status, hand_detail = admin.request("GET", f"/api/requests/{hand_req['id']}")
moved = row_by_role(hand_detail, "technician") if status == 200 else {}
check.ok(
    "the reassignment keeps who / when / why",
    moved.get("reassigned") is True
    and moved.get("reassigned_from_identity_id") == frank["id"]
    and moved.get("assignee_identity_id") == grace["id"]
    and moved.get("reassigned_by") == "h2-frank"
    and moved.get("reassignment_reason") == "smoke: I am on leave"
    and moved.get("reassigned_at"),
    str(
        {
            k: moved.get(k)
            for k in (
                "reassigned",
                "reassigned_from_identity_id",
                "reassigned_by",
                "reassignment_reason",
            )
        }
    ),
)
check.ok(
    "the row is in Grace's approvals queue now",
    any(
        row
        for row in sessions["grace"].request("GET", "/api/requests/approvals/pending?limit=200")[1][
            "items"
        ]
        if row["request_id"] == hand_req["id"]
    ),
)
status, body = decide(
    sessions["grace"], hand_req["id"], hand_row["id"], "approved", "smoke: for Frank"
)
check.ok(
    "Grace decides the reassigned row → the request is approved",
    status == 200 and body.get("status") in ("approved", "pending"),
    f"HTTP {status} status={body.get('status')}",
)

# An owner-less source: the owner role resolves to nobody and an administrator row takes it.
source_a_owner = source_a.get("owner_identity_id")
admin.request("PUT", f"/api/sources/{source_a['id']}", {"owner_identity_id": None})
status, ownerless = submit(sessions["bob"], P_OWNERLESS["id"], justification="smoke: no owner")
admin.request("PUT", f"/api/sources/{source_a['id']}", {"owner_identity_id": source_a_owner})
admin_rows = [a for a in (ownerless or {}).get("approvals", []) if a["role"] == "administrator"]
check.ok(
    "an owner-less route falls back to one administrator row (unassigned, pending)",
    status == 201
    and len(admin_rows) == 1
    and admin_rows[0].get("assignee_identity_id") is None
    and admin_rows[0].get("status") == "pending",
    f"HTTP {status} roles={[(a['role'], a.get('assignee_identity_id')) for a in admin_rows]}",
)
admin.request("PUT", f"/api/sources/{source_a['id']}", {"owner_identity_id": None})
status, preview = admin.request(
    "GET",
    f"/api/requests/routing?access_profile_id={P_OWNERLESS['id']}&identity_id={bob['id']}",
)
admin.request("PUT", f"/api/sources/{source_a['id']}", {"owner_identity_id": source_a_owner})
check.ok(
    "the routing preview names the same fallback (skipped owner → administrator)",
    status == 200
    and preview.get("admin_fallback") is True
    and [step["role"] for step in preview.get("steps", [])] == ["administrator"]
    and preview.get("skipped") == [{"role": "source_owner", "reason": "no source owner"}],
    str({k: preview.get(k) for k in ("steps", "skipped", "admin_fallback")}),
)
status, body = decide(admin, ownerless["id"], admin_rows[0]["id"], "approved", "smoke: admin step")
check.ok(
    "the administrator row decides it → approved",
    status == 200 and body.get("status") in ("approved", "pending"),
    f"HTTP {status} status={body.get('status')}",
)

# --- 6. self-approval + override -----------------------------------------------------------------
print("\n5. self-approval")
status, self_req = submit(sessions["ivy"], P_SELF["id"], justification="smoke: for me, owner of B")
check.ok(
    "Ivy (source B owner) requests for herself (201, pending_override)",
    status == 201 and self_req.get("status") == "pending_override",
    f"HTTP {status} {_detail(self_req)}",
)
owner_row = row_by_role(self_req, "source_owner") if status == 201 else {}
manager_row = row_by_role(self_req, "manager") if status == 201 else {}
check.ok(
    "her owner row is locked, her manager row (Cara) is pending",
    owner_row.get("status") == "locked"
    and owner_row.get("assignee_identity_id") == ivy["id"]
    and manager_row.get("status") == "pending",
    f"owner={owner_row.get('status')} manager={manager_row.get('status')}",
)
status, overrides = admin.request(
    "GET", "/api/overrides?reference_type=access_request_approval&limit=200"
)
mine_over = [
    o
    for o in (overrides or {}).get("items", [])
    if o.get("reference_id") == owner_row.get("id")
    and o.get("reason") == "smoke: for me, owner of B"
    and (o.get("created_at") or "") >= self_req["created_at"]
]
check.ok(
    "an override request to the administrators exists from submit time",
    len(mine_over) == 1 and mine_over[0].get("status") == "pending",
    str([(o.get("status"), o.get("reason")) for o in mine_over]),
)
override_id = mine_over[0]["id"] if mine_over else None
mail = find_in_mailpit("", "self-review override is waiting")
check.ok("the administrators were mailed about the override", mail is not None)
status, body = decide(
    sessions["ivy"], self_req["id"], owner_row.get("id") or 0, "approved", "smoke: mine"
)
check.ok(
    "Ivy cannot decide her own locked row (403)", status == 403, f"HTTP {status} {_detail(body)}"
)
status, body = sessions["ivy"].request(
    "POST", f"/api/overrides/{override_id}/decide", {"approve": True}
)
check.ok(
    "Ivy cannot approve her own override (403)", status == 403, f"HTTP {status} {_detail(body)}"
)
status, body = sessions["alice"].request(
    "POST", f"/api/overrides/{override_id}/decide", {"approve": True}
)
check.ok(
    "a non-admin cannot decide an override (403)", status == 403, f"HTTP {status} {_detail(body)}"
)
status, body = admin.request(
    "POST", f"/api/overrides/{override_id}/decide", {"approve": True, "note": "smoke: allowed once"}
)
check.ok(
    "the bootstrap admin approves the override",
    status == 200 and body.get("status") == "approved",
    f"HTTP {status} {_detail(body)}",
)
status, body = sessions["admin2"].request(
    "POST", f"/api/overrides/{override_id}/decide", {"approve": True}
)
check.ok(
    "an already-decided override cannot be decided again (409)",
    status == 409,
    f"HTTP {status} {_detail(body)}",
)
status, self_req = admin.request("GET", f"/api/requests/{self_req['id']}")
check.ok(
    "the approved override unlocks the row (pending)",
    row_by_role(self_req, "source_owner").get("status") == "pending",
    str(row_by_role(self_req, "source_owner")),
)
status, body = decide(
    sessions["ivy"], self_req["id"], owner_row["id"], "approved", "smoke: mine, after override"
)
check.ok(
    "Ivy still cannot decide her own row herself (403)",
    status == 403,
    f"HTTP {status} {_detail(body)}",
)
status, body = decide(
    admin, self_req["id"], owner_row["id"], "approved", "smoke: decided on the override"
)
check.ok("the admin decides the unlocked row", status == 200, f"HTTP {status} {_detail(body)}")
status, audit = admin.request("GET", "/api/audit?action=request.decide&limit=200")
check.ok(
    "the decision carries override_id in the audit",
    any(row.get("details", {}).get("override_id") == override_id for row in audit["items"]),
    str([row.get("details") for row in audit["items"][:3]]),
)
status, body = decide(admin, self_req["id"], manager_row["id"], "approved", "smoke: manager row")
check.ok(
    "the manager row is decided by the admin → the request is approved (awaiting grant)",
    status == 200 and body.get("status") in ("approved", "pending"),
    f"HTTP {status} status={body.get('status')}",
)
status, body = decide(sessions["ivy"], self_req["id"], owner_row["id"], "approved", "smoke: twice")
check.ok("deciding the same row twice → 409", status == 409, f"HTTP {status} {_detail(body)}")

# The other outcome: a *rejected* override skips the locked row and an administrator takes it.
status, deny_req = submit(sessions["ivy"], P_B_DENY["id"], justification="smoke: deny me once")
check.ok(
    "a second self-request waits for its own override (201, pending_override)",
    status == 201 and deny_req.get("status") == "pending_override",
    f"HTTP {status} {_detail(deny_req)}",
)
deny_owner = row_by_role(deny_req, "source_owner") if status == 201 else {}
deny_mgr = row_by_role(deny_req, "manager") if status == 201 else {}
status, overrides = admin.request(
    "GET", "/api/overrides?reference_type=access_request_approval&limit=200"
)
deny_over = [
    o
    for o in (overrides or {}).get("items", [])
    if o.get("reference_id") == deny_owner.get("id")
    and o.get("reason") == "smoke: deny me once"
    and (o.get("created_at") or "") >= deny_req["created_at"]
]
override_id2 = deny_over[0]["id"] if deny_over else None
check.ok(
    "its override is pending for the administrators",
    len(deny_over) == 1 and deny_over[0].get("status") == "pending",
    str([(o.get("status"), o.get("reason")) for o in deny_over]),
)
# The manager (Cara) decides her row first so that the administrator row is the only one left.
status, body = decide(
    sessions["cara"], deny_req["id"], deny_mgr["id"], "approved", "smoke: manager ok"
)
check.ok(
    "Cara approves her manager row while the override is pending",
    status == 200 and body.get("status") == "pending_override",
    f"HTTP {status} status={body.get('status')}",
)
status, body = admin.request(
    "POST", f"/api/overrides/{override_id2}/decide", {"approve": False, "note": "smoke: denied"}
)
check.ok(
    "the admin rejects the override (200)",
    status == 200 and body.get("status") == "rejected",
    f"HTTP {status} {_detail(body)}",
)
status, deny_detail = admin.request("GET", f"/api/requests/{deny_req['id']}")
denied_owner = row_by_role(deny_detail, "source_owner") if status == 200 else {}
admin_rows = [a for a in (deny_detail or {}).get("approvals", []) if a["role"] == "administrator"]
check.ok(
    "the denied row is skipped ('self-approval denied') and an administrator row is appended",
    denied_owner.get("status") == "skipped"
    and denied_owner.get("skip_reason") == "self-approval denied"
    and len(admin_rows) == 1
    and admin_rows[0].get("assignee_identity_id") is None
    and admin_rows[0].get("status") == "pending"
    and deny_detail.get("status") == "pending",
    str(
        [
            (a["role"], a.get("status"), a.get("skip_reason"))
            for a in (deny_detail or {}).get("approvals", [])
        ]
    ),
)
status, body = decide(admin, deny_req["id"], admin_rows[0]["id"], "approved", "smoke: admin step")
check.ok(
    "the administrator row decides the request → approved",
    status == 200 and body.get("status") in ("approved", "pending"),
    f"HTTP {status} status={body.get('status')}",
)

# --- 7. reminders --------------------------------------------------------------------------------
print("\n6. reminders (two real one-minute waits)")
status, policies = admin.request("GET", "/api/notifications/policies")
for policy in policies:
    if policy["event_key"] in (
        "access_request_approval_pending",
        "access_request_fulfilment_pending",
    ):
        original_policies[policy["event_key"]] = policy
for key in ("access_request_approval_pending", "access_request_fulfilment_pending"):
    status, out = admin.request(
        "PUT",
        f"/api/notifications/policies/{key}",
        {
            "enabled": True,
            "repeat_every": 1,
            "repeat_unit": "minutes",
            "max_repeats": 5,
            "escalate_after_repeats": 4,
            "subject": original_policies[key]["subject"],
            "intro_text": original_policies[key]["intro_text"],
        },
    )
    check.ok(f"policy {key} set to repeat every minute", status == 200)

status, rem_req = submit(sessions["bob"], P_REM["id"])
check.ok("policy-schedule request submitted (Alice approves)", status == 201, f"HTTP {status}")
status, rem_override_req = submit(sessions["bob"], P_REM_OVERRIDE["id"])
check.ok("override-schedule request submitted (3 days)", status == 201, f"HTTP {status}")
status, rem_task_req = submit(sessions["bob"], P_REM_TASK["id"])
check.ok("request for the open-task reminder submitted", status == 201, f"HTTP {status}")
rem_task_req = approve_all(admin, rem_task_req, session_for=sessions["alice"])
check.ok(
    "approved → its grant task stays open for Frank",
    rem_task_req.get("status") == "approved",
    rem_task_req.get("status"),
)
rem_task_id = rem_task_req.get("fulfilment_task_id")
mailpit_delete_all()
status, scan = admin.request("POST", "/api/notifications/scan", {})
check.ok(
    "scan #1 tracks the open items (no reminder yet)",
    status == 200 and scan.get("sent", 0) == 0,
    str(scan),
)
print("      waiting 62 s for the one-minute schedules…")
time.sleep(62)
status, scan = admin.request("POST", "/api/notifications/scan", {})
check.ok("scan #2 sends the due reminders", status == 200 and scan.get("sent", 0) >= 2, str(scan))
alice_rem = wait_for_count(f"h2-alice@{DOMAIN}", "Reminder 1: Approval needed", 1)
check.ok("the policy schedule reminded Alice (occurrence 1)", alice_rem >= 1, f"{alice_rem}")
frank_rem = wait_for_count(f"h2-frank@{DOMAIN}", "Reminder 1: Fulfilment pending", 1)
check.ok(
    "the technician was reminded about the open task (occurrence 1)", frank_rem >= 1, f"{frank_rem}"
)


def reminders_mentioning(profile_name: str, subject: str = "") -> list[dict]:
    """Reminder mails (any recipient) whose ``Item name:`` line is exactly ``profile_name``.

    Profile names in this smoke are prefixes of each other (``H2 rem`` / ``H2 rem-task``), so a
    substring match would count the other profile's mail. ``subject`` narrows to one event
    (``"Approval needed"`` / ``"Fulfilment pending"``): an approved request's grant task keeps
    reminding the technician under the same item name."""
    found = []
    for item in mailpit_messages().get("messages", []):
        if "Reminder" not in item.get("Subject", ""):
            continue
        if subject and subject not in item.get("Subject", ""):
            continue
        text = mailpit_message(item["ID"]).get("Text", "") or ""
        items = [
            line.split(":", 1)[1].strip() for line in text.splitlines() if "Item name:" in line
        ]
        if profile_name in items:
            found.append(item)
    return found


def wait_for_reminder(profile_name: str, subject: str, timeout: float = 60.0) -> int:
    """Poll for a reminder mail of one event naming ``profile_name``.

    A scan only queues the outbox rows; the scheduler tick delivers them up to 30 s later. Reading
    Mailpit right after the scan races that tick whenever the sibling task's mail was already
    delivered by an earlier tick (host, 2026-12-26: queued 11:40:51.9, delivered 11:41:19)."""
    deadline = time.time() + timeout
    while True:
        found = len(reminders_mentioning(profile_name, subject))
        if found >= 1 or time.time() >= deadline:
            return found
        time.sleep(2)


policy_rem = reminders_mentioning(P_REM["name"])
check.ok(
    "the reminder body names the policy-schedule profile",
    len(policy_rem) == 1
    and f"h2-alice@{DOMAIN}" in [e.get("Address") for e in policy_rem[0].get("To", [])],
    str([(m.get("Subject"), m.get("To")) for m in policy_rem]),
)
check.ok(
    "no reminder went out for the 3-day override profile",
    not reminders_mentioning(P_REM_OVERRIDE["name"]),
    str([m.get("Subject") for m in reminders_mentioning(P_REM_OVERRIDE["name"])]),
)
# Close the approval reminder's subject: approve rem_req so its approval rows are decided.
rem_req = approve_all(admin, rem_req, session_for=sessions["alice"])
check.ok(
    "the policy-schedule request is approved (approval reminders stop)",
    rem_req.get("status") == "approved",
    rem_req.get("status"),
)
alice_before = len(reminders_mentioning(P_REM["name"], "Approval needed"))
print("      waiting another 62 s…")
time.sleep(62)
status, scan = admin.request("POST", "/api/notifications/scan", {})
check.ok("scan #3 runs", status == 200, str(scan))
frank_after = wait_for_count(f"h2-frank@{DOMAIN}", "Reminder 2", 1)
check.ok("the still-open task got its second occurrence", frank_after >= 1, f"{frank_after}")
check.ok(
    "the decided approval got no second reminder",
    len(reminders_mentioning(P_REM["name"], "Approval needed")) == alice_before,
    str(len(reminders_mentioning(P_REM["name"], "Approval needed"))),
)
frank_rem_again = wait_for_reminder(P_REM["name"], "Fulfilment pending")
check.ok(
    "the technician was reminded again about the still-open grant task",
    frank_rem_again >= 1,
    f"{frank_rem_again}",
)
status, body = sessions["frank"].request(
    "POST", f"/api/remediation/{rem_task_id}/done", {"note": "smoke: done"}
)
check.ok("Frank closes the reminded task", status == 200, f"HTTP {status}")
# restore the policies
for key, original in original_policies.items():
    status, out = admin.request(
        "PUT",
        f"/api/notifications/policies/{key}",
        {
            "enabled": original["enabled"],
            "repeat_every": original["repeat_every"],
            "repeat_unit": original["repeat_unit"],
            "max_repeats": original["max_repeats"],
            "escalate_after_repeats": original["escalate_after_repeats"],
            "subject": original["subject"],
            "intro_text": original["intro_text"],
        },
    )
    check.ok(
        f"policy {key} restored",
        status == 200 and out.get("repeat_every") == original["repeat_every"],
        f"HTTP {status} {_detail(out)}",
    )

# --- 8. reject, cancel, evidence, RBAC ------------------------------------------------------------
print("\n7. reject, cancel, evidence")
status, rej_req = submit(sessions["bob"], P_REJECT["id"])
rej_row = row_by_role(rej_req, "manager")
status, body = decide(sessions["alice"], rej_req["id"], rej_row["id"], "rejected")
check.ok("a rejection without a comment → 400", status == 400, f"HTTP {status} {_detail(body)}")
status, body = decide(
    sessions["alice"], rej_req["id"], rej_row["id"], "rejected", "smoke: not needed"
)
check.ok(
    "Alice rejects with a comment",
    status == 200 and body.get("status") == "rejected",
    f"HTTP {status} status={body.get('status')}",
)
mail = find_in_mailpit(f"bob@{DOMAIN}", "Rejected:")
check.ok("Bob was told the request was rejected", mail is not None)
status, body = decide(admin, rej_req["id"], rej_row["id"], "approved", "smoke: late")
check.ok(
    "deciding a row of a rejected request → 409", status == 409, f"HTTP {status} {_detail(body)}"
)

status, can_req = submit(sessions["bob"], P_CANCEL["id"])
check.ok("Bob requests the cancel profile (201)", status == 201, f"HTTP {status}")
status, body = sessions["alice"].request(
    "POST", f"/api/requests/{can_req['id']}/cancel", {"comment": "smoke: not mine"}
)
check.ok("a non-participant cannot cancel (403)", status == 403, f"HTTP {status} {_detail(body)}")
status, body = sessions["bob"].request(
    "POST", f"/api/requests/{can_req['id']}/cancel", {"comment": "smoke: changed my mind"}
)
check.ok(
    "the requester cancels his own request",
    status == 200 and body.get("status") == "cancelled",
    f"HTTP {status}",
)
can_row = row_by_role(can_req, "manager")
status, body = decide(admin, can_req["id"], can_row["id"], "approved", "smoke: late")
check.ok(
    "a cancelled request cannot be approved (409)", status == 409, f"HTTP {status} {_detail(body)}"
)
status, body = sessions["bob"].request("POST", f"/api/requests/{can_req['id']}/cancel", {})
check.ok("cancelling twice → 409", status == 409, f"HTTP {status} {_detail(body)}")

status, body = sessions["bob"].request(
    "POST", f"/api/requests/{rej_req['id']}/comments", {"body": "smoke: a comment"}
)
check.ok("a participant adds a comment", status == 201, f"HTTP {status}")
status, detail = sessions["bob"].request("GET", f"/api/requests/{rej_req['id']}")
check.ok(
    "the comment shows on the request",
    any(c.get("body") == "smoke: a comment" for c in detail.get("comments", [])),
    str(detail.get("comments")),
)
check.ok(
    "the request has a timeline",
    len(detail.get("timeline", [])) >= 2,
    str(len(detail.get("timeline", []))),
)

status, stats = admin.request("GET", "/api/requests/stats")
check.ok(
    "stats KPIs: open, pending_override, awaiting_fulfilment, fulfilled_30d, rejected_30d",
    status == 200
    and stats.get("rejected_30d", 0) >= 1
    and stats.get("open", 0) >= 1
    and "pending_override" in stats
    and "awaiting_fulfilment" in stats,
    str(stats),
)
status, listing = admin.request("GET", "/api/requests?status=rejected&limit=50")
check.ok(
    "GET /api/requests?status=rejected filters",
    status == 200
    and listing.get("total", 0) >= 1
    and all(r["status"] == "rejected" for r in listing["items"]),
    f"total={listing.get('total')}",
)
status, listing = admin.request("GET", f"/api/requests?q={urllib.parse.quote('H2 grant')}&limit=50")
check.ok(
    "GET /api/requests?q= searches the profile name",
    status == 200 and any(r["id"] == grant_req["id"] for r in listing["items"]),
    str(listing.get("total")),
)
status, export = admin.request("GET", "/api/requests/export.csv")
rows = list(csv.reader(io.StringIO(export))) if isinstance(export, str) else []
check.ok(
    "CSV export has the pinned columns",
    rows
    and rows[0][:6] == ["id", "status", "identity", "identity_email", "requested_by", "on_behalf"],
    str(rows[:1]),
)
check.ok(
    "CSV export lists the fulfilled request",
    any(r and r[0] == str(grant_req["id"]) for r in rows[1:]),
    f"{len(rows) - 1 if rows else 0} rows",
)
status, export = sessions["auditor"].request("GET", "/api/requests/export.csv")
check.ok("the auditor may export", status == 200, f"HTTP {status}")
status, listing = sessions["auditor"].request("GET", "/api/requests?limit=5")
check.ok(
    "the auditor reads the admin request list",
    status == 200 and listing.get("total", 0) >= 1,
    f"HTTP {status}",
)
status, own = sessions["bob"].request("GET", "/api/requests?limit=200")
admin_total = admin.request("GET", "/api/requests?limit=1")[1]["total"]
check.ok(
    "a plain user's GET /api/requests shows only their own requests",
    status == 200
    and all(r["identity_id"] == bob["id"] for r in own["items"])
    and own["total"] < admin_total,
    f"HTTP {status} own={own.get('total')} admin={admin_total}",
)
status, body = sessions["bob"].request("GET", "/api/requests/approvals/pending")
check.ok("a plain user may read their own approvals queue", status == 200, f"HTTP {status}")
status, body = sessions["bob"].request(
    "PUT", "/api/settings/routing", {"default_revoke_route": ["technician"]}
)
check.ok("a plain user cannot write routing settings (403)", status == 403, f"HTTP {status}")
status, body = sessions["bob"].request("GET", "/api/requests/stats")
check.ok("a plain user gets only their own stats", status == 200, f"HTTP {status}")
status, mine = sessions["bob"].request("GET", "/api/requests/mine?limit=50")
check.ok(
    "/mine lists Bob's requests only",
    status == 200
    and all(r["identity_id"] == bob["id"] for r in mine["items"])
    and len(mine["items"]) >= 5,
    f"{mine.get('total')}",
)
status, verify = admin.request("GET", "/api/audit/verify")
check.ok("audit chain verifies", status == 200 and verify.get("ok") is True, str(verify))
status, audit = admin.request("GET", "/api/audit?action=request.create&limit=200")
check.ok(
    "request.create audited with the route",
    any("route" in (row.get("details") or {}) for row in audit["items"]),
    str(len(audit["items"])),
)
status, audit = admin.request("GET", "/api/audit?action=override.decide&limit=5")
check.ok(
    "override.decide audited", any(row["action"] == "override.decide" for row in audit["items"])
)

set_routing(**routing_defaults)
check.ok(
    "routing settings restored",
    admin.request("GET", "/api/settings/routing")[1]["max_open_per_identity"]
    == routing_defaults["max_open_per_identity"],
)
if check.failures:
    print(f"\n{len(check.failures)} FAILED, {check.passed} passed:")
    for label in check.failures:
        print(f"  - {label}")
    raise SystemExit(1)
print(f"\n{check.passed} checks passed.")
