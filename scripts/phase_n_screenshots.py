#!/usr/bin/env python3
"""Phase N UI walkthrough + screenshots (191–199) with Playwright + system Chromium.

Seeds an authoritative file source (owner Cara, technician Frank) with Alice, Bob, Cara, Frank
and Grace, creates an active Frank→Grace delegation and four requests that cover every deadline
state (scheduled, pending-delegated, expiring and expired), then captures:

    191-request-modal-window       the request modal's Start / Expiry fields
    192-my-requests-deadlines      Bob's requests with the deadline badges
    193-request-drawer-scheduled   the drawer's time-window line for a scheduled request
    194-delegations-list           the delegations list with the supersede note
    195-delegation-editor          the delegation editor modal
    196-approval-delegated         a request drawer whose approval row shows "For Frank Tech"
    197-bulk-request               the bulk-request modal
    198-requests-scheduled-expired the admin requests page with Scheduled / Expired badges
    199-delegations-dark           the delegations list in dark mode

Run from the host against a running stack: ``python3 scripts/phase_n_screenshots.py
http://localhost:8103`` (the base URL is read at import time). It never overwrites 180–190 and
never rotates the admin password (admin/admin must work).

Requires Playwright + system Chromium (see the other phase_*_screenshots.py scripts).
"""

from __future__ import annotations

import http.cookiejar
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8095").rstrip("/")
OUT = Path(__file__).resolve().parent.parent / "docs" / "screenshots"
CHROMIUM = "/usr/bin/chromium"
ADMIN_PASSWORD = "admin"
SMOKE_PASSWORD = "N-Shots-Pass-123!"
DOMAIN = "n-shots.example.com"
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
        with opener.open(req, timeout=90) as resp:
            text = resp.read().decode()
            return resp.status, (json.loads(text) if text else None)
    except urllib.error.HTTPError as exc:
        text = exc.read().decode()
        try:
            return exc.code, json.loads(text) if text else None
        except json.JSONDecodeError:
            return exc.code, text


def upload_csv(source_id: int, csv_body: str) -> int:
    boundary = "----siannshots"
    body = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="file"; filename="n-shots.csv"\r\n'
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
        return resp.status


def identity_by_email(email: str):
    status, body = api("GET", "/api/identities?limit=200")
    for row in (body or {}).get("items", []) if status == 200 else []:
        if row.get("email") == email:
            return row
    return None


def entitlements(source_id: int):
    status, body = api("GET", f"/api/entitlements?source_id={source_id}&limit=200")
    return {r["name"]: r for r in (body or {}).get("items", []) if status == 200}


def csv_body() -> str:
    return (
        "id,name,email,department,manager,groups\n"
        f"1,Alice Manager,alice@{DOMAIN},Engineering,,engineering;admins\n"
        f"2,Bob Worker,bob@{DOMAIN},Engineering,alice@{DOMAIN},engineering\n"
        f"3,Cara Owner,carol@{DOMAIN},Sales,alice@{DOMAIN},sales\n"
        f"4,Frank Tech,frank@{DOMAIN},Operations,alice@{DOMAIN},ops\n"
        "5,Grace Auditor,grace@"
        + DOMAIN
        + ",Finance,alice@"
        + DOMAIN
        + ",finance;n-window;n-delegate;n-expire\n"
    )


def make_profile(name: str, source_id: int, entitlement_id: int, route: list[str]):
    status, body = api(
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
    assert status in (200, 201), f"profile {name}: {status} {body}"
    return body


def submit_for(identity_id: int, profile_id: int, **extra):
    status, body = api(
        "POST",
        "/api/requests",
        {"access_profile_id": profile_id, "identity_id": identity_id, **extra},
    )
    assert status == 201, f"submit: {status} {body}"
    return body


def approve(request_id: int) -> dict:
    _, detail = api("GET", f"/api/requests/{request_id}")
    for row in detail.get("approvals", []):
        if row.get("status") in ("pending", "locked"):
            status, _ = api(
                "POST",
                f"/api/requests/{request_id}/approvals/{row['id']}/decide",
                {"decision": "approved"},
            )
            assert status == 200, f"approve {row.get('role')}: {status}"
    _, detail = api("GET", f"/api/requests/{request_id}")
    return detail


def fulfil(request_id: int) -> dict:
    _, detail = api("GET", f"/api/requests/{request_id}")
    task_id = detail.get("fulfilment_task_id")
    assert task_id, "no grant task to fulfil"
    status, _ = api("POST", f"/api/remediation/{task_id}/done", {"note": "screenshot seed"})
    assert status == 200, f"fulfil: {status}"
    _, detail = api("GET", f"/api/requests/{request_id}")
    return detail


def now_iso(delta: timedelta | None = None) -> str:
    moment = datetime.now(UTC).replace(tzinfo=None)
    if delta is not None:
        moment += delta
    return moment.isoformat()


def seed() -> dict:
    status, _ = api("POST", "/api/auth/login", {"username": "admin", "password": ADMIN_PASSWORD})
    assert status == 200, "admin/admin login failed (this script never rotates it)"
    status, source = api(
        "POST",
        "/api/sources",
        {
            "name": f"Phase N shots {os.getpid()}",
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
    assert status in (200, 201), f"source create: {status}"
    source_id = source["id"]
    assert upload_csv(source_id, csv_body()) == 202, "CSV upload failed"

    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and identity_by_email(f"alice@{DOMAIN}") is None:
        time.sleep(0.5)
    alice = identity_by_email(f"alice@{DOMAIN}")
    bob = identity_by_email(f"bob@{DOMAIN}")
    cara = identity_by_email(f"carol@{DOMAIN}")
    frank = identity_by_email(f"frank@{DOMAIN}")
    grace = identity_by_email(f"grace@{DOMAIN}")
    assert all((alice, bob, cara, frank, grace)), "seeded identities missing"

    # Link the admin login to Cara (the source owner — never an approver, recipient or
    # technician here) so the on-behalf submit_for below has an actor identity without
    # tripping the self-approval / self-remediation guards on Alice's, Grace's or Bob's rows.
    status, _ = api("PUT", "/api/users/1", {"identity_id": cara["id"]})
    assert status == 200, f"link admin to cara: {status}"

    status, _ = api(
        "PUT",
        f"/api/sources/{source_id}",
        {"owner_identity_id": cara["id"], "technician_identity_id": frank["id"]},
    )
    assert status == 200, f"source owner/tech: {status}"

    ents = entitlements(source_id)
    window = make_profile("N window", source_id, ents["n-window"]["id"], ["manager"])
    delegate = make_profile("N delegate", source_id, ents["n-delegate"]["id"], ["technician"])
    expire = make_profile("N expire", source_id, ents["n-expire"]["id"], ["manager"])
    expiring_profile = make_profile("N expiring", source_id, ents["finance"]["id"], ["manager"])

    # An active delegation Frank → Grace (so a technician-routed approval lands on Grace).
    status, delegation = api(
        "POST",
        "/api/delegations",
        {
            "delegator_identity_id": frank["id"],
            "delegate_identity_id": grace["id"],
            "starts_at": now_iso(),
            "ends_at": now_iso(timedelta(hours=1)),
            "reason": "on vacation — Grace approves for me",
        },
    )
    assert status == 201, f"delegation create: {status} {delegation}"

    # A scheduled request (future starts_at → approved into scheduled).
    scheduled = submit_for(
        bob["id"],
        window["id"],
        starts_at=now_iso(timedelta(days=2)),
        justification="start in two days",
    )
    scheduled = approve(scheduled["id"])
    assert scheduled["status"] == "scheduled", f"expected scheduled, got {scheduled['status']}"

    # A delegated request left pending (the approval row shows "For Frank Tech").
    delegated = submit_for(bob["id"], delegate["id"], justification="delegated approval")

    # An expiring request (future expiry → "Expires … in N days").
    expiring = submit_for(
        bob["id"],
        expiring_profile["id"],
        expires_at=now_iso(timedelta(days=30)),
        justification="expires in 30 days",
    )
    expiring = approve(expiring["id"])

    # An expired request (near expiry → fulfil → sweep → expired).
    expired = submit_for(
        bob["id"],
        expire["id"],
        expires_at=now_iso(timedelta(seconds=3)),
        justification="expires soon",
    )
    expired = approve(expired["id"])
    expired = fulfil(expired["id"])
    assert expired["status"] == "fulfilled", f"expected fulfilled, got {expired['status']}"
    deadline_ts = datetime.fromisoformat(expired["expires_at"])
    remaining = (
        max(0.0, (deadline_ts - datetime.now(UTC).replace(tzinfo=None)).total_seconds()) + 1.0
    )
    time.sleep(remaining)
    status, _ = api("POST", "/api/time-bound/run")
    assert status == 200, f"time-bound run: {status}"
    _, expired = api("GET", f"/api/requests/{expired['id']}")
    assert expired["status"] == "expired", f"expected expired, got {expired['status']}"

    # A login for Bob so the my-requests and bulk shots act as him.
    status, user = api(
        "POST",
        "/api/users",
        {
            "username": "n-shots-bob",
            "email": f"n-shots-bob@{DOMAIN}",
            "password": SMOKE_PASSWORD,
            "role": "reviewer",
            "must_change_password": False,
            "identity_id": bob["id"],
        },
    )
    assert status in (200, 201), f"bob user create: {status} {user}"

    return {
        "scheduled_id": scheduled["id"],
        "delegated_id": delegated["id"],
        "expired_id": expired["id"],
        "expiring_id": expiring["id"],
        "bob": bob,
        "frank": frank,
        "grace": grace,
    }


def login(page: Page, username: str, password: str) -> None:
    page.request.post(f"{BASE}/api/auth/logout")
    page.goto(f"{BASE}/login")
    page.wait_for_selector("input[autocomplete=username]")
    page.fill("input[autocomplete=username]", username)
    page.fill("input[autocomplete=current-password]", password)
    page.keyboard.press("Enter")
    page.wait_for_timeout(2200)
    assert "/login" not in page.url and "/change-password" not in page.url, (
        f"login as {username} did not succeed (url={page.url}); admin/admin must remain"
    )


def scroll_main_top(page: Page) -> None:
    page.evaluate(
        """() => {
          for (const el of [document.querySelector('main'), document.querySelector('aside nav')]) {
            if (el) el.scrollTop = 0;
          }
        }"""
    )


def scroll_modal_to(page: Page, selector: str) -> None:
    page.evaluate(
        """([selector]) => {
          const el = document.querySelector(selector);
          if (!el) return;
          let body = el;
          while (body && !(body.scrollHeight > body.clientHeight + 10
                 && /(auto|scroll)/.test(getComputedStyle(body).overflowY))) {
            body = body.parentElement;
          }
          if (!body) return;
          const shift = el.getBoundingClientRect().top - body.getBoundingClientRect().top;
          body.scrollTop += shift - 8;
        }""",
        [selector],
    )
    page.wait_for_timeout(350)


def shot(page: Page, name: str, must: list[str]) -> None:
    scroll_main_top(page)
    for text in must:
        page.wait_for_selector(f"text={text}", timeout=20_000)
    page.wait_for_timeout(700)
    page.screenshot(path=str(OUT / f"{name}.png"), full_page=False, animations="disabled")
    print(f"  saved {name}.png")


def expect_text(page: Page, text: str, label: str) -> None:
    page.wait_for_selector(f"text={text}", timeout=20_000)
    print(f"  asserted {label}: '{text}'")


def toggle_dark(page: Page) -> None:
    page.get_by_role("button", name="Toggle theme").click()
    page.wait_for_function("document.documentElement.classList.contains('dark')")
    page.wait_for_timeout(500)


def main() -> None:
    seeded = seed()
    print("seeded source + delegation + deadline requests")

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROMIUM, args=["--no-sandbox"])
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
        page = ctx.new_page()
        page.set_default_timeout(25_000)

        # --- 191. request modal Start / Expiry (admin) -------------------------------------
        login(page, "admin", ADMIN_PASSWORD)
        page.goto(f"{BASE}/my-requests")
        page.wait_for_selector('[data-testid="new-request"]', timeout=20_000)
        page.locator('[data-testid="new-request"]').click()
        page.wait_for_selector('[role="dialog"]', timeout=20_000)
        # Pick a profile so the routing preview resolves alongside the window fields.
        page.locator('[data-testid="request-profile-input"]').fill("N window")
        page.wait_for_selector('[data-testid="request-profile-option"]', timeout=20_000)
        page.locator('[data-testid="request-profile-option"]').first.click()
        page.wait_for_selector('[data-testid="request-selected-profile"]', timeout=20_000)
        scroll_modal_to(page, '[data-testid="request-starts-at"]')
        shot(
            page,
            "191-request-modal-window",
            ["Start (optional)", "Expiry (optional)", "Who approves", "N window"],
        )
        page.locator('[role="dialog"]').get_by_role("button", name="Cancel").click()
        page.wait_for_selector('[role="dialog"]', state="detached")

        # --- 192. my-requests deadline badges (as Bob) -------------------------------------
        login(page, "n-shots-bob", SMOKE_PASSWORD)
        page.goto(f"{BASE}/my-requests")
        page.wait_for_selector('[data-testid="my-request-deadline"]', timeout=20_000)
        page.wait_for_selector('[data-testid="my-request-status"]:has-text("Scheduled")', timeout=20_000)
        page.wait_for_selector('[data-testid="my-request-status"]:has-text("Expired")', timeout=20_000)
        shot(
            page,
            "192-my-requests-deadlines",
            ["My requests", "Starts"],
        )

        # --- 193. request drawer time window (scheduled) -----------------------------------
        login(page, "admin", ADMIN_PASSWORD)
        page.goto(f"{BASE}/requests/{seeded['scheduled_id']}")
        page.wait_for_selector('[data-testid="request-detail"]', timeout=20_000)
        page.wait_for_selector('[data-testid="request-deadline"]', timeout=20_000)
        page.wait_for_selector('[data-testid="request-detail-status"]:has-text("Scheduled")', timeout=20_000)
        shot(
            page,
            "193-request-drawer-scheduled",
            ["Starts"],
        )
        page.goto(f"{BASE}/requests")

        # --- 194. delegations list ---------------------------------------------------------
        page.goto(f"{BASE}/delegations")
        page.wait_for_selector('[data-testid="delegation-supersede-note"]', timeout=20_000)
        page.wait_for_selector("text=Frank Tech", timeout=20_000)
        page.wait_for_selector("text=Grace Auditor", timeout=20_000)
        shot(
            page,
            "194-delegations-list",
            [
                "Delegations",
                "A new delegation ends the current one.",
                "Frank Tech",
                "Grace Auditor",
            ],
        )

        # --- 195. delegation editor modal ---------------------------------------------------
        page.locator('[data-testid="delegation-new"]').click()
        page.wait_for_selector('[role="dialog"]', timeout=20_000)
        page.wait_for_selector("text=New delegation", timeout=20_000)
        shot(
            page,
            "195-delegation-editor",
            [
                "New delegation",
                "Delegator",
                "Delegate",
                "Starts (UTC)",
                "Ends (UTC)",
                "Reason (required)",
            ],
        )
        page.locator('[role="dialog"]').get_by_role("button", name="Cancel").click()
        page.wait_for_selector('[role="dialog"]', state="detached")

        # --- 196. request drawer with the delegated banner ---------------------------------
        page.goto(f"{BASE}/requests/{seeded['delegated_id']}")
        page.wait_for_selector('[data-testid="request-detail"]', timeout=20_000)
        page.wait_for_selector('[data-testid="approval-delegated"]', timeout=20_000)
        expect_text(page, "For Frank Tech", "the delegated banner on the approval row")
        shot(
            page,
            "196-approval-delegated",
            ["For Frank Tech", "Grace Auditor"],
        )

        # --- 197. bulk-request modal (as Bob) ----------------------------------------------
        login(page, "n-shots-bob", SMOKE_PASSWORD)
        page.goto(f"{BASE}/my-requests")
        page.wait_for_selector('[data-testid="bulk-request"]', timeout=20_000)
        page.locator('[data-testid="bulk-request"]').click()
        page.wait_for_selector('[role="dialog"]', timeout=20_000)
        page.wait_for_selector("text=Bulk request access", timeout=20_000)
        shot(
            page,
            "197-bulk-request",
            ["Bulk request access", "Start (optional)", "Expiry (optional)"],
        )
        page.keyboard.press("Escape")
        page.wait_for_selector('[role="dialog"]', state="detached")

        # --- 198. requests page scheduled / expired chips (admin) ---------------------------
        login(page, "admin", ADMIN_PASSWORD)
        page.goto(f"{BASE}/requests")
        page.wait_for_selector('[data-testid="admin-request-status"]:has-text("Scheduled")', timeout=20_000)
        page.wait_for_selector("text=Expiring 30 d", timeout=20_000)
        page.wait_for_selector('[data-testid="admin-request-status"]:has-text("Expired")', timeout=20_000)
        page.wait_for_selector('[data-testid="admin-request-deadline"]', timeout=20_000)
        shot(
            page,
            "198-requests-scheduled-expired",
            ["Access requests", "Expiring 30 d"],
        )

        # --- 199. delegations dark mode -----------------------------------------------------
        page.goto(f"{BASE}/delegations")
        page.wait_for_selector('[data-testid="delegation-supersede-note"]', timeout=20_000)
        toggle_dark(page)
        shot(
            page,
            "199-delegations-dark",
            ["Delegations", "A new delegation ends the current one.", "Frank Tech"],
        )

        browser.close()

    print("\n191–199 captured.")


if __name__ == "__main__":
    main()
