#!/usr/bin/env python3
"""Phase H run 2 UI walkthrough + screenshots (100–111) with Playwright + system Chromium.

Seeds the request scenario through the API (two authoritative file sources, logins linked to
the identities, two requestable access profiles), then walks every surface the brief names as
the real user and asserts rendered text rather than only the absence of console errors:

    100-request-modal           Bob → My requests → Request access: the Ops profile picked (its
                                route has both legs), routing preview naming Alice (manager) and
                                Frank (source owner), justification
    101-my-requests             /my-requests as Bob: pending + approved rows with status badges
    102-my-request-detail       /my-requests/{id}: step bar, approvals in parallel (both still
                                waiting), fulfilment box, comment field
    103-approvals-card          /approvals as Alice: her card with Approve / Reject / Reassign
    104-reassign-modal          the Reassign modal (target select, picked person, reason) — the
                                product shows no exclusion rule here; the recipient is only
                                filtered out of the person picker
    105-locked-override-state   Alice requests Engineering for Diego (on behalf) → the locked row,
                                override request, the drawer's "Self-approval overrides" section
    106-admin-overrides         admin → /approvals → Overrides: the pending override, Approve
    107-requests-page           admin → /requests: KPI chips, filters, the table, export
    108-request-drawer          the request drawer with approvals history: Alice's row reassigned
                                to Grace (from Alice, reason shown) and Frank's row reassigned to
                                Grace then approved by Grace (who, when, comment)
    109-grant-task              Frank → /remediation/{id}: "What to grant" with the checklist
    110-profile-route-editor    admin → /access-profiles → Edit: route presets, roles, reminders
    111-notification-bell       Alice's bell dropdown with request links

The walkthrough is real: step 104 submits Alice's reassignment to Grace instead of pressing
Escape, Frank reassigns his source-owner row to Grace through the API, and Grace decides that
row — so step 108 captures a history that exists, not two rows still waiting.

Prerequisites: a running instance (default http://localhost:8095) with the ``mailpit``
overlay up and the admin password still ``admin`` (this script never rotates it).

    /tmp/pw/bin/python scripts/phase_h2_screenshots.py [base_url]

Exits non-zero if any console error, failed API response or missing rendered text.
"""

from __future__ import annotations

import http.cookiejar
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8095").rstrip("/")
OUT = Path(__file__).resolve().parent.parent / "docs" / "screenshots"
CHROMIUM = "/usr/bin/chromium"
ADMIN_PASSWORD = "admin"
DOMAIN = "h2-shots.example.com"
USER_PASSWORD = "Shots-Pass-123!"
OUT.mkdir(parents=True, exist_ok=True)

jar = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))


def api(method: str, path: str, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        BASE + path,
        data=data,
        method=method,
        headers={
            "Accept": "application/json",
            **({"Content-Type": "application/json"} if data else {}),
        },
    )
    try:
        with opener.open(req, timeout=60) as resp:
            text = resp.read().decode()
            return resp.status, (json.loads(text) if text else None)
    except urllib.error.HTTPError as exc:
        text = exc.read().decode()
        try:
            return exc.code, json.loads(text) if text else None
        except json.JSONDecodeError:
            return exc.code, text


def upload_csv(source_id: int, filename: str, csv_body: str) -> dict:
    boundary = "----siashots"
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
    with opener.open(req, timeout=120) as resp:
        return json.loads(resp.read().decode())


EMPLOYEES_CSV = (
    "id,name,email,department,manager,groups\n"
    f"1,Alice Manager,alice@{DOMAIN},Engineering,,engineering;ops;all-staff\n"
    f"2,Bob Worker,bob@{DOMAIN},Engineering,alice@{DOMAIN},engineering\n"
    f"3,Diego Report,diego@{DOMAIN},Engineering,alice@{DOMAIN},engineering\n"
    f"4,Frank Tech,frank@{DOMAIN},Operations,alice@{DOMAIN},ops\n"
    f"5,Grace Reviewer,grace@{DOMAIN},Finance,alice@{DOMAIN},finance\n"
)

# Scenario names are unique per run-family so re-runs never meet "already holds" / "duplicate".
PROFILE_OPS = "H2 shots Ops access"
PROFILE_ENG = "H2 shots Engineering access"
# The reassignment reasons are asserted on the shot-108 history rows.
ALICE_REASON = "I am on leave next week; Grace covers the approvals."
FRANK_REASON = "Grace owns the ops roster this month."
GRACE_COMMENT = "Ops roster confirmed with Frank."


def find_source(name: str) -> dict | None:
    status, listing = api("GET", "/api/sources?limit=50")
    for row in (listing or {}).get("items", []) if status == 200 else []:
        if row.get("name") == name:
            return row
    return None


def make_source(name: str) -> dict | None:
    """Create (or reuse) an authoritative file source — names are unique."""
    existing = find_source(name)
    if existing is not None:
        return existing
    status, source = api(
        "POST",
        "/api/sources",
        {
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
        },
    )
    return source if status in (200, 201) else None


def identity_by_email(email: str) -> dict | None:
    status, listing = api("GET", f"/api/identities?q={urllib.parse.quote(email)}&limit=20")
    for row in (listing or {}).get("items", []) if status == 200 else []:
        if row.get("email") == email:
            return row
    return None


def ensure_user(username: str, identity_id: int | None, role: str) -> int | None:
    status, listing = api("GET", "/api/users?limit=200")
    rows = listing if status == 200 and isinstance(listing, list) else []
    for row in rows:
        if row.get("username") == username:
            return row["id"]
    status, user = api(
        "POST",
        "/api/users",
        {
            "username": username,
            "email": f"{username}@{DOMAIN}",
            "password": USER_PASSWORD,
            "role": role,
            "must_change_password": False,
            "identity_id": identity_id,
        },
    )
    return user.get("id") if status in (200, 201) else None


def entitlement_by_name(source_id: int, name: str) -> dict | None:
    status, listing = api("GET", f"/api/entitlements?source_id={source_id}&limit=200")
    for row in (listing or {}).get("items", []) if status == 200 else []:
        if row.get("name") == name and row.get("source_id") == source_id:
            return row
    return None


def ensure_profile(
    name: str, source_id: int, entitlement_ids: list[int], route: list[str] | None
) -> dict | None:
    # The access-profile list ignores ``q`` (Phase A shape): filter client-side.
    status, listing = api("GET", "/api/access-profiles?limit=200")
    rows = listing.get("items", []) if isinstance(listing, dict) else (listing or [])
    for row in rows if status == 200 else []:
        if row.get("name") == name:
            return row
    status, profile = api(
        "POST",
        "/api/access-profiles",
        {
            "name": name,
            "description": "Operations group membership for the H2 walkthrough",
            "source_id": source_id,
            "entitlement_ids": entitlement_ids,
            "requestable": True,
            "approval_route": route,
        },
    )
    if status not in (200, 201):
        print(f"        (profile {name}: HTTP {status} {profile})")
    return profile if status in (200, 201) else None


def as_user(username: str, password: str):
    """Return an ``api()`` bound to a fresh cookie jar logged in as ``username``."""
    session_jar = http.cookiejar.CookieJar()
    session = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(session_jar))

    def call(method: str, path: str, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(
            f"{BASE}{path}",
            data=data,
            method=method,
            headers={
                "Accept": "application/json",
                **({"Content-Type": "application/json"} if data else {}),
            },
        )
        try:
            with session.open(req, timeout=60) as resp:
                text = resp.read().decode()
                return resp.status, (json.loads(text) if text else None)
        except urllib.error.HTTPError as exc:
            text = exc.read().decode()
            try:
                return exc.code, json.loads(text) if text else None
            except urllib.JSONDecodeError:
                return exc.code, text

    status, _ = call("POST", "/api/auth/login", {"username": username, "password": password})
    assert status == 200, f"login as {username} failed (HTTP {status})"
    return call


def submit(
    username: str, password: str, profile_id: int, identity_id: int | None = None, **extra
) -> tuple[int, object]:
    """Submit a request as ``username`` through a separate cookie jar."""
    payload = {
        "access_profile_id": profile_id,
        "justification": extra.pop("justification", "Walkthrough access"),
        **extra,
    }
    if identity_id is not None:
        payload["identity_id"] = identity_id
    return as_user(username, password)("POST", "/api/requests", payload)


def pristine(detail: dict) -> bool:
    """True when every approval row still waits for its original assignee.

    The walkthrough reassigns both rows of Bob's Ops request and has Grace decide one, so a
    request left behind by an earlier run no longer shows the parallel, untouched approvals
    that steps 102/103 need — the seed cancels it and submits a fresh one.
    """
    approvals = detail.get("approvals") or []
    return bool(approvals) and all(
        row["status"] == "pending" and not row.get("reassigned") for row in approvals
    )


def seed() -> dict:
    """One authoritative source, linked logins, two requestable profiles, one open request."""
    status, _ = api("POST", "/api/auth/login", {"username": "admin", "password": ADMIN_PASSWORD})
    assert status == 200, "admin/admin login failed during seed (this script never rotates it)"

    source = make_source("H2 shots employees")
    assert source, "could not create the file source"
    upload_csv(source["id"], "employees.csv", EMPLOYEES_CSV)

    alice = identity_by_email(f"alice@{DOMAIN}")
    bob = identity_by_email(f"bob@{DOMAIN}")
    diego = identity_by_email(f"diego@{DOMAIN}")
    frank = identity_by_email(f"frank@{DOMAIN}")
    grace = identity_by_email(f"grace@{DOMAIN}")
    assert alice and bob and diego and frank and grace, (
        "the five identities did not come out of the sync"
    )

    # Frank owns the source (the "source owner" leg of the Ops route) and is the technician.
    status, _ = api(
        "PUT",
        f"/api/sources/{source['id']}",
        {"owner_identity_id": frank["id"], "technician_identity_id": frank["id"]},
    )
    assert status == 200, f"setting source owner/technician failed: {_}"

    ops = entitlement_by_name(source["id"], "ops")
    all_staff = entitlement_by_name(source["id"], "all-staff")
    engineering = entitlement_by_name(source["id"], "engineering")
    assert ops and all_staff and engineering, "the groups did not become entitlements"

    profile_ops = ensure_profile(
        PROFILE_OPS, source["id"], [ops["id"], all_staff["id"]], ["manager", "source_owner"]
    )
    profile_eng = ensure_profile(
        PROFILE_ENG, source["id"], [engineering["id"], all_staff["id"]], ["manager"]
    )
    assert profile_ops and profile_eng, "could not create the two access profiles"

    # Default routes and technician; the per-profile routes above take precedence.
    status, routing = api("GET", "/api/settings/routing")
    payload = {
        **{
            k: v
            for k, v in (routing or {}).items()
            if k in ("allow_self_review", "default_technician_identity_id", "fallback_to_admins")
        },
        "default_approval_route": ["manager", "source_owner", "administrator"],
        "default_fulfilment_route": ["technician", "administrator"],
        "default_revoke_route": ["technician", "source_owner", "administrator"],
        "default_technician_identity_id": frank["id"],
        "max_open_per_identity": max(int((routing or {}).get("max_open_per_identity") or 5), 50),
        "allow_self_review": False,
        "allow_on_behalf": True,
        "require_justification": False,
    }
    status, _ = api("PUT", "/api/settings/routing", payload)
    assert status == 200, f"saving routing settings failed: {_}"

    ensure_user("h2s_alice", alice["id"], "reviewer")
    ensure_user("h2s_bob", bob["id"], "reviewer")
    ensure_user("h2s_frank", frank["id"], "reviewer")
    ensure_user("h2s_grace", grace["id"], "reviewer")

    # Fresh requests for the walkthrough: Bob → Ops (two approvals, untouched: step 102 shows
    # them in parallel and step 103/104 need Alice's card), Alice → Engineering for Diego (her
    # own manager row locks → override pending).
    bob_call = as_user("h2s_bob", USER_PASSWORD)
    status, listing = api("GET", f"/api/requests?q={urllib.parse.quote(PROFILE_OPS)}&limit=100")
    existing = (listing or {}).get("items", []) if status == 200 else []
    bob_request = None
    for row in existing:
        if row["identity_id"] != bob["id"] or row["status"] not in ("pending", "pending_override"):
            continue
        if bob_request is None and pristine(api("GET", f"/api/requests/{row['id']}")[1] or {}):
            bob_request = row
        else:
            # Left behind by an earlier run (rows reassigned / decided): Bob cancels it so the
            # one-open-request rule lets a fresh one through.
            status, out = bob_call(
                "POST",
                f"/api/requests/{row['id']}/cancel",
                {"comment": "Superseded by a new walkthrough run"},
            )
            assert status == 200, (
                f"cancelling stale request #{row['id']} failed: HTTP {status} {out}"
            )
    if bob_request is None:
        status, bob_request = bob_call(
            "POST",
            "/api/requests",
            {
                "access_profile_id": profile_ops["id"],
                "justification": "Need the ops group to cover on-call rotations next quarter.",
                "comment": "Starting with the runbook access only.",
            },
        )
        assert status == 201, f"Bob's request failed: HTTP {status} {bob_request}"
    status, listing = api("GET", f"/api/requests?q={urllib.parse.quote(PROFILE_ENG)}&limit=100")
    existing = (listing or {}).get("items", []) if status == 200 else []
    diego_open = [
        row
        for row in existing
        if row["identity_id"] == diego["id"] and row["status"] in ("pending", "pending_override")
    ]
    # The walkthrough approves the override at step 106, so a request left from an earlier
    # run no longer shows the locked state: cancel it and submit a fresh one.
    for stale in diego_open:
        if stale["status"] != "pending_override":
            api(
                "POST",
                f"/api/requests/{stale['id']}/cancel",
                {"comment": "Superseded by a new walkthrough run"},
            )
    diego_open = [row for row in diego_open if row["status"] == "pending_override"]
    if diego_open:
        alice_request = diego_open[0]
    else:
        status, alice_request = submit(
            "h2s_alice",
            USER_PASSWORD,
            profile_eng["id"],
            identity_id=diego["id"],
            justification="Diego joined the platform team and needs the engineering group.",
        )
        if status == 409:
            # The one open request per (identity, profile) is already pending: reuse it.
            every = api("GET", f"/api/requests?q={urllib.parse.quote(PROFILE_ENG)}&limit=100")[1]
            alice_request = next(
                row
                for row in (every or {}).get("items", [])
                if row["identity_id"] == diego["id"]
                and row["access_profile_id"] == profile_eng["id"]
                and row["status"] == "pending"
            )
        else:
            assert status == 201, f"Alice's on-behalf request failed: HTTP {status} {alice_request}"
    status, alice_request = api("GET", f"/api/requests/{alice_request['id']}")

    # The override request for Alice's locked manager row (if the row is still locked). Alice asks
    # for it herself, so the administrator's decision lands in her inbox (step 111).
    overrides = [
        row for row in (alice_request.get("overrides") or []) if row.get("status") == "pending"
    ]
    if not overrides and any(
        row["status"] == "locked" for row in alice_request.get("approvals", [])
    ):
        locked_row = next(row for row in alice_request["approvals"] if row["status"] == "locked")
        status, out = as_user("h2s_alice", USER_PASSWORD)(
            "POST",
            "/api/overrides",
            {
                "reference_type": "access_request_approval",
                "reference_id": locked_row["id"],
                "requested_for_identity_id": alice["id"],
                "reason": "I am Diego's manager and the only engineering approver this week; "
                "my director agreed in writing.",
            },
        )
        assert status in (200, 201), f"override request failed: HTTP {status} {out}"
        status, alice_request = api("GET", f"/api/requests/{alice_request['id']}")

    # An approved request whose grant task is open for Frank (technician) — the grant task page.
    status, listing = api("GET", "/api/remediation?status=open&kind=grant&limit=200")
    grant_tasks = [
        row
        for row in (listing or {}).get("items", [])
        if row.get("assignee_identity_id") == frank["id"]
    ]
    grant_task_id = grant_tasks[0]["id"] if grant_tasks else None
    if grant_task_id is None:
        # Bob requests Engineering for himself: his manager row goes to Alice, the admin
        # approves it, and the grant task lands on Frank (the technician, not the recipient).
        status, listing = api("GET", "/api/requests?q=Engineering&limit=100")
        existing = (listing or {}).get("items", []) if status == 200 else []
        bobs_open = [
            row
            for row in existing
            if row["identity_id"] == bob["id"]
            and row["access_profile_id"] == profile_eng["id"]
            and row["status"] in ("pending", "pending_override")
        ]
        if bobs_open:
            request_id = bobs_open[0]["id"]
        else:
            status, approved = submit(
                "h2s_bob",
                USER_PASSWORD,
                profile_eng["id"],
                justification="I am covering the engineering on-call rota next month.",
            )
            if status == 409:
                # An approved request is still open: reuse its grant task instead.
                every = api("GET", "/api/requests?q=Engineering&limit=100")[1] or {}
                done = [
                    row
                    for row in every.get("items", [])
                    if row["identity_id"] == bob["id"]
                    and row["access_profile_id"] == profile_eng["id"]
                    and row["status"] == "approved"
                ]
                request_id = done[0]["id"] if done else None
                assert request_id, f"Bob's Engineering request failed: HTTP {status} {approved}"
            else:
                assert status == 201, f"Bob's Engineering request failed: HTTP {status} {approved}"
                request_id = approved["id"]
        status, detail = api("GET", f"/api/requests/{request_id}")
        if detail["status"] in ("pending", "pending_override"):
            for row in detail["approvals"]:
                if row["status"] == "pending":
                    status, detail = api(
                        "POST",
                        f"/api/requests/{request_id}/decide",
                        {
                            "approval_id": row["id"],
                            "decision": "approved",
                            "comment": "Approved for the on-call rota.",
                        },
                    )
                    assert status == 200, f"approving failed: HTTP {status} {detail}"
        status, detail = api("GET", f"/api/requests/{request_id}")
        grant_task_id = detail.get("fulfilment_task_id")
    assert grant_task_id, "no open grant task for the technician"
    return {
        "alice": alice,
        "bob": bob,
        "diego": diego,
        "frank": frank,
        "grace": grace,
        "profile_ops": profile_ops,
        "profile_eng": profile_eng,
        "bob_request": bob_request,
        "alice_request": alice_request,
        "grant_task_id": grant_task_id,
    }


def scroll_main_top(page: Page) -> None:
    """Scroll the page scroller (``<main>``) and the sidebar nav back to the top.

    ``scroll_into_view_if_needed`` and focused inputs leave ``<main>`` a few pixels down, so
    the page title behind a modal is cut under the top bar in the capture.
    """
    page.evaluate(
        """() => {
          for (const el of [document.querySelector('main'), document.querySelector('aside nav')]) {
            if (el) el.scrollTop = 0;
          }
        }"""
    )


def settle_overlay(page: Page) -> None:
    """Wait for every running animation, then assert an overlay's dim layer starts at the top.

    The modal / drawer panel animates in (250 ms); a capture taken before the animation ends
    shows the panel mid-flight. ``document.getAnimations()`` is awaited to ``finished`` and two
    frames are given to the compositor before the screenshot (which also disables animations, so
    a late CSS transition can never be caught half-way). A ``fixed inset-0`` overlay that is
    rendered inside a ``space-y-*`` page container gets a ``margin-top`` and starts below the
    top bar - an undimmed band slicing the brand and the top bar - so the dim layer's box is
    asserted to start at y <= 1 whenever an overlay is open.
    """
    page.evaluate(
        """async () => {
          await Promise.all(document.getAnimations().map((a) => a.finished.catch(() => {})));
          await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
        }"""
    )
    tops = page.evaluate(
        """() => [...document.querySelectorAll('[aria-modal="true"]')].map((panel) =>
          (panel.closest('.fixed.inset-0') ?? panel).getBoundingClientRect().top)"""
    )
    for top in tops:
        if top > 1:
            raise AssertionError(
                f"overlay dim layer starts at y={top:.0f}, not at the viewport top"
            )


def shot(page: Page, name: str, *, main_top: bool = True) -> None:
    if main_top:
        scroll_main_top(page)
    page.wait_for_timeout(700)
    settle_overlay(page)
    page.screenshot(path=str(OUT / f"{name}.png"), full_page=False, animations="disabled")
    print(f"  saved {name}.png")


VIEWPORT = {"width": 1440, "height": 900}
TALL_VIEWPORT = {"width": 1440, "height": 1100}


def use_viewport(page: Page, viewport: dict) -> None:
    page.set_viewport_size(viewport)
    page.wait_for_timeout(300)


def assert_whole(page: Page, selector: str, label: str, inside: str | None = None) -> None:
    """Fail unless ``selector`` is fully inside the viewport (and inside ``inside`` when given).

    A half-cut line is the defect this guards against: the bottom edge of the element must be
    above the bottom edge of its scroll container and of the window, the top edge below the
    container's top.
    """
    box = page.locator(selector).first.bounding_box()
    assert box, f"{label}: {selector} not visible"
    top_limit = 0
    bottom_limit = page.viewport_size["height"]
    if inside:
        parent = page.locator(inside).first.bounding_box()
        assert parent, f"{label}: container {inside} not visible"
        top_limit = max(top_limit, parent["y"])
        bottom_limit = min(bottom_limit, parent["y"] + parent["height"])
    assert box["y"] >= top_limit - 0.5, f"{label}: top edge cut ({box['y']} < {top_limit})"
    assert box["y"] + box["height"] <= bottom_limit + 0.5, (
        f"{label}: bottom edge cut ({box['y'] + box['height']:.0f} > {bottom_limit})"
    )
    print(f"  {label} whole: y {box['y']:.0f}–{box['y'] + box['height']:.0f}")


def open_bell(page: Page) -> None:
    """Open the bell and wait for the panel's own refresh (inbox, review and approval counts).

    Opening the panel re-reads every number it renders (decisions made on the page do not
    navigate, so the mount-time read can be stale); the badge and the rows can only be compared
    once those responses have landed.
    """
    with (
        page.expect_response(
            lambda r: "/api/notifications/inbox" in r.url and r.request.method == "GET"
        ),
        page.expect_response(
            lambda r: "/api/reviews/counts" in r.url and r.request.method == "GET"
        ),
        page.expect_response(
            lambda r: "/api/requests/approvals/pending" in r.url and r.request.method == "GET"
        ),
    ):
        page.click('[data-testid="notification-bell-button"]')
    page.wait_for_selector('[data-testid="notification-bell-dropdown"]')
    page.wait_for_timeout(400)


def assert_bell_accounts_for_badge(page: Page) -> None:
    """The badge number equals the rows the panel lists: one row per pending kind + every unread.

    Read the badge itself (not the API) and compare it with the sum of the pending rows' numbers
    and the unread rows the panel lists; the panel must list every unread notification the API
    counts (the panel lists unread rows only - a read notification is not shown and not counted).
    """
    page.wait_for_function(
        "() => { const b = document.querySelector('[data-testid=\"notification-bell-count\"]');"
        " return b && /^\\d+$/.test(b.textContent.trim()); }",
        timeout=10_000,
    )
    badge = page.locator('[data-testid="notification-bell-count"]')
    badge_total = int(badge.inner_text())
    pending_rows = page.locator(
        '[data-testid="notification-pending-reviews"],'
        ' [data-testid="notification-pending-approvals"]'
    )
    listed = sum(
        int(pending_rows.nth(i).inner_text().split()[0]) for i in range(pending_rows.count())
    )
    unread_rows = page.locator('[data-testid^="notification-item-"][data-unread="true"]').count()
    api_unread = page.request.get(f"{BASE}/api/notifications/unread-count").json()["unread"]
    assert unread_rows == api_unread, (
        f"the panel lists {unread_rows} unread rows, the API counts {api_unread}"
    )
    assert badge_total == listed + unread_rows, (
        f"bell badge {badge_total} != listed {listed} pending + {unread_rows} unread rows"
    )
    print(
        f"  asserted bell badge {badge_total} = {listed} pending + {unread_rows} unread rows"
        f" (all {api_unread} unread listed; read rows are not listed)"
    )


def login(page: Page, username: str, password: str) -> None:
    # A logout call keeps one page and its console / response listeners, so the error
    # accounting stays complete across users.
    page.request.post(f"{BASE}/api/auth/logout")
    page.goto(f"{BASE}/login")
    page.wait_for_selector("input[autocomplete=username]")
    page.fill("input[autocomplete=username]", username)
    page.fill("input[autocomplete=current-password]", password)
    page.keyboard.press("Enter")
    page.wait_for_timeout(2200)
    assert "/login" not in page.url and "/change-password" not in page.url, (
        f"login as {username} did not succeed (url={page.url}); "
        "the admin password must stay admin/admin"
    )


def type_reason(page: Page, selector: str, text: str) -> None:
    """Type a dialog's reason one key at a time and prove that every character landed.

    ``fill()`` sets the value in one go, so a dialog that lost the focus after the first
    keystroke (0.9.1: the modal effect re-ran on every parent render and pulled the focus to
    the Close button) still produced a perfect screenshot. ``press_sequentially`` sends one key
    event per character as a user does; the assertion fails when the focus left the field.
    """
    field = page.locator(selector).first
    field.click()
    field.press_sequentially(text, delay=25)
    value = field.input_value()
    assert value == text, f"the field lost the focus while typing: {value!r} != {text!r}"
    print(f"  typed {len(text)} characters into {selector} without losing the focus")


def expect_text(page: Page, text: str, label: str) -> None:
    page.wait_for_selector(f"text={text}", timeout=20_000)
    print(f"  asserted {label}: '{text}'")


def wait_no_toast(page: Page) -> None:
    page.wait_for_function(
        "() => ![...document.querySelectorAll('[role=status]')].some(t => t.offsetParent !== null)",
        timeout=10_000,
    )


def scroll_modal_to(page: Page, selector: str) -> None:
    """Scroll an element to the top of the modal body (the window does not scroll)."""
    scroll_modal_by(page, selector, "top")
    page.wait_for_timeout(350)


def scroll_modal_by(page: Page, selector: str, edge: str) -> None:
    """Align ``selector`` with the modal body's ``edge`` (``top`` or ``bottom``)."""
    page.evaluate(
        """([selector, edge]) => {
          const el = document.querySelector(selector);
          if (!el) return;
          let body = el;
          while (body && !(body.scrollHeight > body.clientHeight + 10
                 && /(auto|scroll)/.test(getComputedStyle(body).overflowY))) {
            body = body.parentElement;
          }
          if (!body) return;
          const shift = el.getBoundingClientRect()[edge] - body.getBoundingClientRect()[edge];
          body.scrollTop += edge === 'top' ? shift - 8 : shift + 8;
        }""",
        [selector, edge],
    )
    page.wait_for_timeout(300)


MODAL_BODY = '[role="dialog"] > div.overflow-y-auto'
DRAWER_BODY = '[role="dialog"] .overflow-y-auto'


def main() -> None:
    seeded = seed()
    print(
        f"seeded: Bob's request #{seeded['bob_request']['id']},"
        f" Alice's #{seeded['alice_request']['id']},"
        f" grant task #{seeded['grant_task_id']}"
    )
    console_errors: list[str] = []
    api_failures: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROMIUM, args=["--no-sandbox"])
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
        page = ctx.new_page()
        page.set_default_timeout(25_000)
        page.on(
            "console",
            lambda msg: (
                console_errors.append(msg.text)
                if msg.type == "error"
                and "401" not in msg.text
                and "Failed to load user resource" not in msg.text
                else None
            ),
        )
        page.on("pageerror", lambda exc: console_errors.append(f"pageerror: {exc}"))
        # Deliberate refusals are not failures: the shell polls /auth/me while signed out
        # (401 on /login), and the lock is proven by the 403 the walkthrough triggers on
        # purpose when the recipient tries to close their own grant task.
        expected_failures = {
            ("401", "/api/auth/me"),
            ("403", "/decide"),
        }

        def on_response(resp) -> None:
            if resp.status < 400 or "/api/" not in resp.url:
                return
            path = urllib.parse.urlparse(resp.url).path
            if (str(resp.status), path) in expected_failures:
                return
            api_failures.append(f"{resp.status} {resp.url}")

        page.on("response", on_response)

        # ---- 100. request modal with the routing preview (as Bob). The Ops profile's route has
        # both legs (manager + source owner), so the preview names two approvers.
        login(page, "h2s_bob", USER_PASSWORD)
        page.goto(f"{BASE}/my-requests")
        page.wait_for_selector('[data-testid="new-request"]')
        page.click('[data-testid="new-request"]')
        page.wait_for_selector('[data-testid="request-profile-input"]')
        page.fill('[data-testid="request-profile-input"]', PROFILE_OPS)
        page.wait_for_selector('[data-testid="request-profile-option"]')
        page.click('[data-testid="request-profile-option"]')
        page.wait_for_selector('[data-testid="request-routing-preview"]')
        expect_text(page, "Alice Manager", "routing preview names Alice (manager)")
        expect_text(page, "Frank Tech", "routing preview names Frank (source owner)")
        preview = page.locator('[data-testid="request-routing-sentence"]').inner_text()
        assert "Alice Manager" in preview and "Frank Tech" in preview, preview
        type_reason(
            page,
            '[data-testid="request-justification"]',
            "Refresher access for the quarterly internal audit.",
        )
        page.wait_for_timeout(400)
        assert_whole(page, '[data-testid="request-routing-sentence"]', "routing preview")
        # Focusing the justification scrolls the modal body so the hint under it is half under
        # the footer edge; bring the last field and its hint whole into view before the shot.
        scroll_modal_by(page, '[data-testid="request-note"] + p', "bottom")
        assert_whole(
            page, "text=Visible to the approvers with the request.", "note hint", MODAL_BODY
        )
        assert_whole(page, '[data-testid="request-note"]', "note field", MODAL_BODY)
        shot(page, "100-request-modal")
        page.keyboard.press("Escape")
        page.wait_for_timeout(400)

        # ---- 101. my requests (list)
        page.goto(f"{BASE}/my-requests")
        page.wait_for_selector('[data-testid="my-request-status"]')
        expect_text(page, PROFILE_OPS, "Bob's Ops request is listed")
        shot(page, "101-my-requests")

        # ---- 102. my request detail (step bar, approvals, fulfilment) ----------------------------
        # A taller viewport: the drawer's comment field and action button sit under its footer
        # at 900 px, and no named element may be captured half-cut.
        use_viewport(page, TALL_VIEWPORT)
        page.goto(f"{BASE}/my-requests/{seeded['bob_request']['id']}")
        page.wait_for_selector('[data-testid="request-step-bar"]')
        expect_text(page, "Alice Manager", "the manager approval row")
        expect_text(page, "Frank Tech", "the source-owner approval row")
        page.wait_for_timeout(400)
        assert_whole(page, '[data-testid="request-approvals"]', "approvals list", DRAWER_BODY)
        assert_whole(page, '[data-testid="request-comment-send"]', "comment action button")
        shot(page, "102-my-request-detail", main_top=False)
        use_viewport(page, VIEWPORT)

        # ---- 103/104. approvals card + reassign modal (as Alice)
        login(page, "h2s_alice", USER_PASSWORD)
        page.goto(f"{BASE}/approvals")
        page.wait_for_selector('[data-testid="approval-card"]')
        card = page.locator(
            f'[data-testid="approval-card"][data-request-id="{seeded["bob_request"]["id"]}"]'
        )
        assert card.count() == 1, "Alice's card for Bob's request is missing"
        card.scroll_into_view_if_needed()
        page.wait_for_timeout(400)
        assert_whole(
            page,
            f'[data-testid="approval-card"][data-request-id="{seeded["bob_request"]["id"]}"]',
            "Alice's card",
        )
        shot(page, "103-approvals-card", main_top=False)
        card.locator('[data-testid^="reassign-open-"]').click()
        page.wait_for_selector('[data-testid="reassign-target"]')
        page.select_option('[data-testid="reassign-target"]', "other")
        page.wait_for_selector('[data-testid="reassign-other-input"]')
        page.fill('[data-testid="reassign-other-input"]', "Grace")
        page.wait_for_timeout(300)
        page.click("text=Grace Reviewer")
        type_reason(
            page,
            '[data-testid="reassign-reason"]',
            ALICE_REASON,
        )
        page.wait_for_timeout(400)
        assert_whole(page, '[data-testid="reassign-reason"]', "reassign reason", MODAL_BODY)
        shot(page, "104-reassign-modal")
        # Submit the reassignment (the scenario continues with it in step 108).
        page.click('[data-testid="reassign-submit"]')
        page.wait_for_selector('[role="status"]')
        wait_no_toast(page)
        page.wait_for_timeout(400)
        status, detail = api("GET", f"/api/requests/{seeded['bob_request']['id']}")
        manager_row = next(row for row in detail["approvals"] if row["role"] == "manager")
        assert manager_row["reassigned"] and manager_row["assignee_name"] == "Grace Reviewer", (
            f"step 104 did not reassign Alice's row to Grace: {manager_row}"
        )
        print("  step 104 submitted: Alice's manager row now waits for Grace Reviewer")

        # ---- 105. locked / override state (Alice's on-behalf request for Diego). Tall viewport
        # like 102/108: the overrides section and the locked note must both be whole.
        use_viewport(page, TALL_VIEWPORT)
        page.goto(f"{BASE}/my-requests/{seeded['alice_request']['id']}")
        page.wait_for_selector('[data-testid="request-override-row"]')
        expect_text(page, "Self-approval overrides", "the overrides section")
        page.wait_for_selector('[data-testid="approval-locked-note"]')
        expect_text(page, "on behalf of Diego Report", "the on-behalf line names Diego")
        page.wait_for_timeout(400)
        scroll_modal_to(page, '[data-testid="request-approvals"]')
        assert_whole(page, '[data-testid="approval-locked-note"]', "locked note", DRAWER_BODY)
        assert_whole(page, '[data-testid="request-override-row"]', "override row", DRAWER_BODY)
        shot(page, "105-locked-override-state", main_top=False)
        use_viewport(page, VIEWPORT)
        wait_no_toast(page)

        # 105b. the same lock on the approvals page (Alice's locked card under "Waiting for an
        # override"). After step 104 Alice has no open card left, so wait for the locked one.
        page.goto(f"{BASE}/approvals")
        page.wait_for_selector('[data-testid="locked-card"]')
        expect_text(page, "Waiting for an override", "the locked section")
        locked_card = page.locator(
            '[data-testid="locked-card"]',
            has_text=f"View request #{seeded['alice_request']['id']}",
        ).first
        assert locked_card.count() == 1, "Alice's locked card for Diego's request is missing"
        locked_card.scroll_into_view_if_needed()
        expect_text(page, "also its requester or recipient", "the locked explanation")
        page.wait_for_timeout(300)
        assert_whole(page, '[data-testid="locked-card"]', "Alice's locked card")
        shot(page, "105b-approvals-locked-banner", main_top=False)
        wait_no_toast(page)

        # ---- 106. admin decides the override
        login(page, "admin", ADMIN_PASSWORD)
        page.goto(f"{BASE}/approvals")
        page.wait_for_selector('[role="tab"]')
        page.get_by_role("tab", name="Overrides").click()
        page.wait_for_selector('[data-testid="override-approve"]')
        row = page.locator("tr", has_text=f"Access request #{seeded['alice_request']['id']}").first
        row.locator('[data-testid="override-approve"]').click()
        page.wait_for_selector('[data-testid="override-decide-submit"]')
        type_reason(
            page,
            "[placeholder='Why is this access acceptable?']",
            "Approved: director confirmed in writing.",
        )
        page.wait_for_timeout(400)
        assert_whole(page, '[data-testid="override-decide-submit"]', "override decision button")
        shot(page, "106-admin-overrides")
        page.click('[data-testid="override-decide-submit"]')
        wait_no_toast(page)

        # ---- 107. requests page with KPI chips
        page.goto(f"{BASE}/requests")
        page.wait_for_selector("text=Waiting for override")
        page.wait_for_selector(f"text=#{seeded['bob_request']['id']}")
        page.wait_for_timeout(500)
        shot(page, "107-requests-page")

        # ---- 108. request drawer with approvals history ----------------------------------------
        # Frank reassigns his source-owner row to Grace (other identity) and Grace decides it, so
        # the drawer shows one row still waiting after a reassignment and one decided row.
        request_id = seeded["bob_request"]["id"]
        frank_call = as_user("h2s_frank", USER_PASSWORD)
        status, detail = api("GET", f"/api/requests/{request_id}")
        owner_row = next(row for row in detail["approvals"] if row["role"] == "source_owner")
        if not owner_row["reassigned"]:
            status, out = frank_call(
                "POST",
                f"/api/requests/{request_id}/approvals/{owner_row['id']}/reassign",
                {
                    "target_role": "other",
                    "target_identity_id": seeded["grace"]["id"],
                    "reason": FRANK_REASON,
                },
            )
            assert status == 200, f"Frank's reassignment failed: HTTP {status} {out}"
        status, detail = api("GET", f"/api/requests/{request_id}")
        owner_row = next(row for row in detail["approvals"] if row["role"] == "source_owner")
        if owner_row["status"] != "approved":
            grace_call = as_user("h2s_grace", USER_PASSWORD)
            status, out = grace_call(
                "POST",
                f"/api/requests/{request_id}/approvals/{owner_row['id']}/decide",
                {"decision": "approved", "comment": GRACE_COMMENT},
            )
            assert status == 200, f"Grace's decision failed: HTTP {status} {out}"
        status, detail = api("GET", f"/api/requests/{request_id}")
        manager_row = next(row for row in detail["approvals"] if row["role"] == "manager")
        owner_row = next(row for row in detail["approvals"] if row["role"] == "source_owner")
        assert manager_row["reassigned"] and manager_row["status"] == "pending", manager_row
        assert owner_row["reassigned"] and owner_row["status"] == "approved", owner_row
        assert detail["status"] == "pending", (
            "the request must still wait for Grace on the manager row"
        )

        use_viewport(page, TALL_VIEWPORT)
        page.goto(f"{BASE}/requests/{request_id}")
        page.wait_for_selector('[data-testid="request-detail"]')
        page.wait_for_selector('[data-testid="request-approval-row"]')
        manager = page.locator('[data-testid="request-approval-row"][data-status="pending"]').first
        decided = page.locator('[data-testid="request-approval-row"][data-status="approved"]').first
        # The reassigned row: who it came from, who holds it now, and the reason in plain text.
        expect_text(page, "Grace Reviewer", "the row now waits for Grace")
        # The "from" name and the actor's name are resolved in follow-up requests (users, then
        # identities): wait for the whole sentence, then assert it in display names.
        manager.locator('[data-testid="approval-reassigned-note"]').get_by_text(
            "Reassigned by Alice Manager from Alice Manager"
        ).wait_for()
        reassigned_note = manager.locator('[data-testid="approval-reassigned-note"]').inner_text()
        actor = "Reassigned by Alice Manager from Alice Manager on"
        assert actor in reassigned_note, reassigned_note
        assert "h2s_" not in reassigned_note, reassigned_note
        assert ALICE_REASON in reassigned_note, reassigned_note
        expect_text(page, "Reassigned", "the Reassigned badge")
        # The decided row: decision, who, when, comment — after Frank's reassignment to Grace.
        decided.get_by_text("Approved by Grace Reviewer on").wait_for()
        decided_text = decided.inner_text()
        assert "Reassigned by Frank Tech from Frank Tech" in decided_text, decided_text
        assert FRANK_REASON in decided_text, decided_text
        assert "Approved by Grace Reviewer on" in decided_text, decided_text
        assert "h2s_" not in decided_text, decided_text
        assert GRACE_COMMENT in decided_text, decided_text
        print(f"  history asserted: {reassigned_note!r}")
        page.wait_for_timeout(600)
        scroll_modal_by(
            page, '[data-testid="request-approval-row"][data-status="approved"]', "bottom"
        )
        assert_whole(page, '[data-testid="request-approvals"]', "approvals history", DRAWER_BODY)
        assert_whole(page, '[data-testid="request-comment-send"]', "comment action button")
        shot(page, "108-request-drawer", main_top=False)
        use_viewport(page, VIEWPORT)

        # ---- 109. grant task page (checklist) as Frank
        login(page, "h2s_frank", USER_PASSWORD)
        page.goto(f"{BASE}/remediation/{seeded['grant_task_id']}")
        page.wait_for_selector('[data-testid="grant-checklist"]')
        expect_text(page, "What to grant", "the grant card")
        expect_text(page, "Mark access granted", "the grant action")
        page.locator('[data-testid="grant-check"]').first.check()
        page.wait_for_timeout(300)
        shot(page, "109-grant-task")

        # ---- 110. access profile route editor (admin). Taller viewport: the entitlement list and
        # the route presets must both be whole — no row half under the modal header.
        login(page, "admin", ADMIN_PASSWORD)
        use_viewport(page, TALL_VIEWPORT)
        page.goto(f"{BASE}/access-profiles")
        # The table is client-paginated (25/page): wait for it, then walk to the page holding
        # the Ops profile (the pager's Next button only exists when there is a next page).
        page.wait_for_selector("tbody tr")
        row = page.locator("tr", has_text=PROFILE_OPS).first
        next_button = page.get_by_role("button", name="Next page")
        for _ in range(6):
            if row.count():
                break
            if not next_button.count():
                break
            next_button.click()
            page.wait_for_timeout(300)
        assert row.count(), f"{PROFILE_OPS} is not in the access profile list"
        row.get_by_role("button", name="Edit").click()
        page.wait_for_selector('[data-testid="profile-route-presets"]')
        page.wait_for_selector('[data-testid="profile-reminder"]')
        page.wait_for_selector('[data-testid="profile-entitlement-row"]')
        scroll_modal_to(page, '[data-testid="profile-entitlement-row"]')
        page.wait_for_timeout(400)
        # Align the list box top instead of its first row: the first row sat half under the header.
        page.evaluate(
            """() => {
              const first = document.querySelector('[data-testid="profile-entitlement-row"]');
              const list = first.parentElement;
              let body = list;
              while (body && !(body.scrollHeight > body.clientHeight + 10
                     && /(auto|scroll)/.test(getComputedStyle(body).overflowY))) {
                body = body.parentElement;
              }
              if (body) {
                const shift = list.getBoundingClientRect().top - body.getBoundingClientRect().top;
                body.scrollTop += shift - 12;
              }
            }"""
        )
        page.wait_for_timeout(300)
        assert_whole(
            page, '[data-testid="profile-entitlement-row"]', "first entitlement row", MODAL_BODY
        )
        assert_whole(page, '[data-testid="profile-route-presets"]', "route presets", MODAL_BODY)
        shot(page, "110-profile-route-editor")
        page.keyboard.press("Escape")
        page.wait_for_timeout(400)
        use_viewport(page, VIEWPORT)

        # ---- 111. bell dropdown with request links (Alice)
        login(page, "h2s_alice", USER_PASSWORD)
        page.goto(f"{BASE}/my-requests")
        page.wait_for_selector('[data-testid="notification-bell-button"]')
        open_bell(page)
        # The panel renders before its inbox request resolves: wait for the first row.
        page.wait_for_selector('[data-testid^="notification-item-"]')
        items = page.locator('[data-testid^="notification-item-"]')
        assert items.count() >= 1, "Alice has no notifications"
        titles = [items.nth(i).inner_text() for i in range(items.count())]
        assert any("access" in title.lower() or "approv" in title.lower() for title in titles), (
            titles
        )
        # The override decision names the profile and the request — never the storage key.
        assert any(
            "Override approved" in title
            and "Engineering access" in title
            and "access_request_approval" not in title
            for title in titles
        ), titles
        assert_whole(page, '[data-testid="notification-bell-dropdown"]', "bell dropdown")
        assert_bell_accounts_for_badge(page)
        page.wait_for_timeout(400)
        shot(page, "111-notification-bell")
        page.keyboard.press("Escape")

        browser.close()

    if console_errors:
        print("\nConsole errors:")
        for line in console_errors:
            print(f"  {line}")
    if api_failures:
        print("\nFailed API responses:")
        for line in api_failures:
            print(f"  {line}")
    assert not console_errors and not api_failures, "console errors or failed API responses"
    print(f"\nAll 12 screenshots saved to {OUT}.")


if __name__ == "__main__":
    main()
