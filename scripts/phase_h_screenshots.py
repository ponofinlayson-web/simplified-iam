#!/usr/bin/env python3
"""Phase H UI walkthrough + screenshots (80–91) with Playwright + system Chromium.

Seeds governance data through the API (the real user path where it matters, API for the rest),
then captures every surface the brief names and asserts rendered text rather than only the
absence of console errors:

    80-precedence-modal          Identities → Precedence: a pending reorder (a source moved with its
                                 arrow button) and the live impact preview below
    81-identity-provenance       identity detail → the Provenance card (attribute source,
                                 locked manager, every attribute with its source)
    82-identities-manager        Identities: the Manager column with a lock badge and the
                                 "Attributes from" column
    83-manager-modal             the Manager modal for a locked identity (Unlock / Save and lock)
    84-source-owner-technician   source Settings tab: Owner and Technician selects saved
    85-routing-settings          Settings → Routing card: routes per action, default technician,
                                 max open tasks, allow self-review
    86-policies-tab              Email modal → Reminders & escalation (the policy table)
    87-templates-tab             Email modal → Message templates
    88-campaign-locked-banner    campaign Review queue as the reviewer whose own access is in
                                 scope: the locked banner with Request override / Reassign
    89-reassign-modal            the reassign modal (role select + reason)
    90-approvals-tab             /approvals: the override request with Approve / Reject
    91-my-tasks                  /my-tasks as the technician: a remediation task + Mark done
    92-remediation-page          /remediation: counts, filters, the task table
    93-remediation-task          /remediation/{id}: What to remove / Why / Assignment / Actions
    94-notification-bell         the bell dropdown with an unread notification and Mark all read

Prerequisites: a running instance (default http://localhost:8095) with the ``mailpit``
overlay up and the admin password still ``admin`` (this script never rotates it).

    uv venv /tmp/pw && uv pip install --python /tmp/pw/bin/python playwright
    /tmp/pw/bin/python scripts/phase_h_screenshots.py [base_url]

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
DOMAIN = "gov-shots.example.com"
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
    f"1,Alice Manager,alice@{DOMAIN},Engineering,,admins;engineering\n"
    f"2,Bob Worker,bob@{DOMAIN},Engineering,alice@{DOMAIN},engineering;finance-app\n"
    f"3,Frank Tech,frank@{DOMAIN},Operations,alice@{DOMAIN},ops\n"
)
SECOND_CSV = (
    "id,name,email,department,manager,groups\n"
    f"1,Alice Manager,alice@{DOMAIN},Platform,,admins;engineering\n"
    f"2,Bob Worker,bob@{DOMAIN},Sales,alice@{DOMAIN},sales;engineering\n"
    f"3,Frank Tech,frank@{DOMAIN},Operations,bob@{DOMAIN},ops\n"
)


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
    status, listing = api("GET", f"/api/identities?q={email}&limit=20")
    for row in (listing or {}).get("items", []) if status == 200 else []:
        if row.get("email") == email:
            return row
    return None


def ensure_user(username: str, identity_id: int | None, role: str) -> int | None:
    status, listing = api("GET", "/api/users?limit=200")
    for row in listing if status == 200 and isinstance(listing, list) else []:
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


def seed() -> dict:
    """Two authoritative sources, a locked manager, a technician, a locked campaign, a task."""
    status, _ = api("POST", "/api/auth/login", {"username": "admin", "password": ADMIN_PASSWORD})
    assert status == 200, "admin/admin login failed during seed (this script never rotates it)"

    source_a = make_source("Shots employees")
    source_b = make_source("Shots second feed")
    assert source_a and source_b, "could not create the two file sources"
    upload_csv(source_a["id"], "employees.csv", EMPLOYEES_CSV)
    upload_csv(source_b["id"], "second.csv", SECOND_CSV)

    # Order B > A so Bob's attributes come from B; the modal will show a draft flip back to A.
    status, precedence = api("GET", "/api/identities/precedence")
    if status == 200 and precedence.get("source_ids") != [source_b["id"], source_a["id"]]:
        status, _ = api(
            "PUT",
            "/api/identities/precedence",
            {"source_ids": [source_b["id"], source_a["id"]], "confirm": True},
        )
        assert status == 200, f"setting precedence failed: {_}"

    alice = identity_by_email(f"alice@{DOMAIN}")
    bob = identity_by_email(f"bob@{DOMAIN}")
    frank = identity_by_email(f"frank@{DOMAIN}")
    assert alice and bob and frank, "the three identities did not come out of the sync"

    # Bob's manager set by hand (Alice) and locked.
    status, _ = api(
        "PUT",
        f"/api/identities/{bob['id']}",
        {"manager_identity_id": alice["id"], "manager_locked": True},
    )
    assert status == 200, f"locking Bob's manager failed: {_}"

    # Frank owns and repairs the employees source.
    status, _ = api(
        "PUT",
        f"/api/sources/{source_a['id']}",
        {"owner_identity_id": frank["id"], "technician_identity_id": frank["id"]},
    )
    assert status == 200, f"setting source owner/technician failed: {_}"

    # Default technician + routes with a preview-able shape.
    status, routing = api("GET", "/api/settings/routing")
    assert status == 200, f"routing settings missing: {_}"
    payload = {
        "revoke_route": ["technician", "source_owner", "administrator"],
        "approval_route": ["manager", "source_owner", "administrator"],
        "fulfilment_route": ["source_owner", "administrator"],
        "default_technician_identity_id": frank["id"],
        "max_open_per_identity": routing.get("max_open_per_identity") or 5,
        "allow_self_review": False,
    }
    status, _ = api("PUT", "/api/settings/routing", payload)
    assert status == 200, f"saving routing settings failed: {_}"

    # Logins linked to the identities (the walkthrough signs in as each).
    ensure_user("shots_alice", alice["id"], "reviewer")
    ensure_user("shots_frank", frank["id"], "reviewer")

    # Cancel every open task Frank already holds (ids are reused by SQLite, so a stale task
    # cannot be told from a fresh one after the fact). The tasks this seed creates below are
    # then the only open ones, which keeps them on the first page of /remediation.
    status, stale_tasks = api(
        "GET", f"/api/remediation?assignee={frank['id']}&status=open&limit=100"
    )
    for stale in (stale_tasks or {}).get("items", []) if status == 200 else []:
        api("POST", f"/api/remediation/{stale['id']}/cancel", {"note": "superseded"})

    # A campaign reviewed by Alice (no manager) over Alice's own access → locked items.
    name = "Quarterly access review — shots"
    status, listing = api("GET", f"/api/campaigns?q={urllib.parse.quote(name)}&limit=20")
    for row in (listing or {}).get("items", []) if status == 200 else []:
        if row.get("name") == name:
            api("DELETE", f"/api/campaigns/{row['id']}")
    status, campaign = api(
        "POST",
        "/api/campaigns",
        {
            "name": name,
            "description": "Engineering and Operations access, Q4.",
            "reviewer_identity_id": alice["id"],
            "scope": {"all_sources": False, "source_ids": [source_a["id"]]},
            "revoke_route": ["technician", "source_owner", "administrator"],
            "allow_self_review": False,
        },
    )
    assert status == 201, f"campaign create failed: {_}"
    campaign_id = campaign["id"]
    status, generated = api("POST", f"/api/campaigns/{campaign_id}/generate")
    assert status == 200, f"generate failed: {_}"
    status, campaign = api("POST", f"/api/campaigns/{campaign_id}/start")
    assert status == 200, f"start failed: {_}"

    status, items = api("GET", f"/api/campaigns/{campaign_id}/items?decision=pending&limit=200")
    rows = (items or {}).get("items", [])
    alice_items = [row for row in rows if row["identity_id"] == alice["id"]]
    bob_items = [row for row in rows if row["identity_id"] == bob["id"]]
    assert alice_items, "Alice has no items about herself in scope"

    # One pending override request from Alice for her first locked item (the Approvals shot).
    # Pending rows sort last and SQLite reuses ids, so read every pending row (not the first
    # page) and retire requests that predate their campaign (its deleted predecessor) or whose
    # campaign is gone (campaign_id is null on the row).
    status, overrides = api("GET", "/api/overrides?status=pending&limit=200")
    pending_rows = [
        row
        for row in (overrides or {}).get("items", [])
        if row.get("reference_type") == "campaign_item"
    ]
    status, campaigns = api("GET", "/api/campaigns?limit=200")
    campaign_started = {
        row["id"]: row.get("created_at") for row in (campaigns or {}).get("items", [])
    }
    for row in pending_rows:
        campaign_created = campaign_started.get(row.get("campaign_id"))
        orphaned = campaign_created is None or row["created_at"] < campaign_created
        if not orphaned:
            continue
        status, _ = api(
            "POST",
            f"/api/overrides/{row['id']}/decide",
            {"approve": False, "note": "The reviewed item no longer exists (retired by the seed)."},
        )
        assert status == 200, f"retiring stale override {row['id']} failed: {_}"
        row["status"] = "rejected"
    pending_ids = {
        row["reference_id"]
        for row in pending_rows
        if row["status"] == "pending" and row["reference_id"] in {r["id"] for r in rows}
    }
    if alice_items[0]["id"] not in pending_ids:
        status, _ = api(
            "POST",
            "/api/overrides",
            {
                "reference_type": "campaign_item",
                "reference_id": alice_items[0]["id"],
                "reason": "I am the only engineer who knows this system; my director has "
                "agreed in writing.",
            },
        )
        assert status in (200, 201), f"override request failed: {_}"

    # One revoke by Bob → a remediation task routed to Frank (technician), one by Alice
    # for Bob's second entitlement so Frank has two tasks and the page shows counts.
    status, decided = api(
        "POST",
        f"/api/campaigns/{campaign_id}/items/{bob_items[0]['id']}/decide",
        {
            "decision": "revoked",
            "comment": "Finance app access is no longer needed for the engineering role.",
        },
    )
    assert status == 200, f"revoke failed: {_}"
    if len(bob_items) > 1:
        api(
            "POST",
            f"/api/campaigns/{campaign_id}/items/{bob_items[1]['id']}/decide",
            {"decision": "revoked", "comment": "Duplicate entitlement; kept on the other account."},
        )
    status, tasks = api("GET", f"/api/remediation?assignee={frank['id']}&status=open&limit=100")
    task_rows = (tasks or {}).get("items", [])
    assert task_rows, "no open remediation task was routed to the technician"
    api("POST", "/api/email/pump")
    return {
        "alice": alice,
        "bob": bob,
        "frank": frank,
        "source_a": source_a,
        "source_b": source_b,
        "campaign_id": campaign_id,
        "task_id": task_rows[0]["id"],
        "task_identity": task_rows[0]["identity_name"] or task_rows[0]["identity_username"],
        "generated": generated.get("created", len(rows)),
    }


def shot(page: Page, name: str) -> None:
    page.wait_for_timeout(600)
    page.screenshot(path=str(OUT / f"{name}.png"), full_page=False)
    print(f"  saved {name}.png")


def login(page: Page, username: str, password: str) -> None:
    # A fresh browser context per user would also work; a logout call keeps one page and its
    # console / response listeners, so the error accounting stays complete across users.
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
    page.wait_for_timeout(350)


def impact_counters(page: Page) -> dict[str, int]:
    """The three impact-preview counters, keyed by their label."""
    return page.evaluate(
        """() => Object.fromEntries(
             [...document.querySelectorAll('[data-testid="precedence-impact"] .grid > div')]
             .map((card) => [card.querySelectorAll('p')[1].textContent.trim(),
                             Number(card.querySelectorAll('p')[0].textContent)]))"""
    )


def impact_counters_line(page: Page) -> str:
    counters = impact_counters(page)
    return (
        f"{counters.get('Attribute source')} attribute sources / "
        f"{counters.get('Manager changed')} managers / {counters.get('Value changes')} values"
    )


def box_gap(page: Page, inner: str, outer: str, edge: str) -> float | None:
    """``outer`` box edge minus ``inner`` box edge, in px (negative = ``inner`` spills out)."""
    return page.evaluate(
        """([innerSel, outerSel, edge]) => {
          const a = document.querySelector(innerSel), b = document.querySelector(outerSel);
          if (!a || !b) return null;
          const ra = a.getBoundingClientRect(), rb = b.getBoundingClientRect();
          if (edge === 'bottom') return Math.round(rb.bottom - ra.bottom);
          return Math.round(ra.top - rb.top);
        }""",
        [inner, outer, edge],
    )


def assert_fully_inside(page: Page, selector: str, container: str, label: str) -> None:
    """The element's box must lie wholly within the container's (nothing sliced by a footer)."""
    page.wait_for_timeout(200)
    top = box_gap(page, selector, container, "top")
    bottom = box_gap(page, selector, container, "bottom")
    assert top is not None and bottom is not None and top >= 0 and bottom >= 0, (
        f"{label}: not fully inside {container} (top={top}, bottom={bottom})"
    )
    print(f"  asserted {label} fully visible ({top}px below the top, {bottom}px above the bottom)")


# The modal's scrollable body (Modal.tsx: header / div.overflow-y-auto / footer siblings).
MODAL_BODY = '[role="dialog"] > div.overflow-y-auto'

# |label bottom - digit bottom| for every tab count pill on the page.
TAB_PILL_BASELINE_GAP_JS = """
() => [...document.querySelectorAll('[role="tab"] .rounded-full')].map(pill => {
  const tab = pill.parentElement;
  const text = (node) =>
    [...node.childNodes].find((n) => n.nodeType === 3 && n.textContent.trim());
  const a = document.createRange(), b = document.createRange();
  a.selectNodeContents(text(tab));
  b.selectNodeContents(text(pill));
  return Math.abs(a.getClientRects()[0].bottom - b.getClientRects()[0].bottom);
})
"""


def main() -> None:
    seeded = seed()
    print(
        f"seeded: campaign #{seeded['campaign_id']} ({seeded['generated']} items),"
        f" task #{seeded['task_id']} for Frank"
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
                if msg.type == "error" and "Failed to load resource" not in msg.text
                else None
            ),
        )
        page.on("pageerror", lambda exc: console_errors.append(f"pageerror: {exc}"))
        # Deliberate refusals are not failures: the shell polls /auth/me while signed out
        # (401 on /login), and the self-review lock is proven by the 403 the walkthrough
        # triggers on purpose in step 88.
        expected_failures = {
            ("401", "/api/auth/me"),
            ("403", "/decide"),
        }

        def on_response(resp) -> None:
            if resp.status < 400 or "/api/" not in resp.url:
                return
            path = urllib.parse.urlparse(resp.url).path
            if (str(resp.status), path) in expected_failures or (
                resp.status == 403 and path.endswith("/decide")
            ):
                return
            api_failures.append(f"{resp.status} {resp.url}")

        page.on("response", on_response)

        # ---- 80. precedence modal with a REAL pending reorder and its impact preview -----------
        login(page, "admin", ADMIN_PASSWORD)
        page.goto(f"{BASE}/identities")
        page.wait_for_selector('[data-testid="open-precedence"]')
        page.click('[data-testid="open-precedence"]')
        page.wait_for_selector('[data-testid="precedence-row"]')
        page.wait_for_selector('[data-testid="precedence-impact"]')
        page.wait_for_timeout(900)
        rows = page.locator('[data-testid="precedence-row"]')
        assert rows.count() >= 2, "the precedence modal needs two authoritative sources"
        names = [
            rows.nth(i).locator('[data-testid="precedence-source-name"]').inner_text()
            for i in range(rows.count())
        ]
        assert "Shots employees" in names and "Shots second feed" in names, names
        assert names.index("Shots second feed") < names.index("Shots employees"), (
            f"the seed must put Shots second feed above Shots employees, got {names}"
        )
        print(f"  asserted order: {' > '.join(names)}")
        # A real pending reorder: move the second feed below the employees feed with its button.
        # Both feeds carry the same three people with different departments and managers, so the
        # preview must report attribute-source, manager and value changes.
        page.get_by_role("button", name="Move Shots second feed down").click()
        page.wait_for_selector('[data-testid="precedence-impact"] .grid', timeout=10_000)
        page.wait_for_function(
            "() => !document.querySelector('[data-testid=\"precedence-impact\"]')"
            "?.textContent.includes('Recalculating')",
            timeout=10_000,
        )
        page.wait_for_timeout(500)
        counters = impact_counters(page)
        assert all(value > 0 for value in counters.values()), f"impact preview counters: {counters}"
        impact = page.locator('[data-testid="precedence-impact"]').inner_text()
        assert "The new order changes nothing" not in impact, impact
        assert "No identities are affected" not in impact, impact
        apply_button = page.locator('[data-testid="precedence-apply"]')
        assert apply_button.is_enabled(), "precedence-apply must be enabled for a pending reorder"
        assert page.get_by_text("Order saved").count() == 0, "the order must read as unsaved"
        assert "Unsaved order" in page.locator('[role="dialog"]').inner_text()
        draft_names = [
            page.locator('[data-testid="precedence-row"]')
            .nth(i)
            .locator('[data-testid="precedence-source-name"]')
            .inner_text()
            for i in range(rows.count())
        ]
        first, second = draft_names.index("Shots employees"), draft_names.index("Shots second feed")
        assert first < second, draft_names
        print(f"  asserted pending reorder: {' > '.join(draft_names)}")
        print(f"  asserted impact preview {counters}: {impact_counters_line(page)}")
        shot(page, "80-precedence-modal")
        # Applying the draft puts Shots employees on top, which the later steps rely on.
        apply_button.click()
        page.wait_for_selector("text=Precedence applied", timeout=20_000)
        wait_no_toast(page)
        # Two "Close" controls live in this modal (the X and the footer button).
        page.locator('[role="dialog"] button', has_text="Close").click()
        page.wait_for_selector('[role="dialog"]', state="detached")
        page.wait_for_timeout(400)

        # ---- 82. identities: manager column + attributes from -----------------------------------
        page.goto(f"{BASE}/identities")
        page.wait_for_selector('[data-testid="manager-cell"]')
        expect_text(page, "Bob Worker", "identities list shows Bob")
        bob_row = page.locator("tr", has_text=f"bob@{DOMAIN}")
        assert bob_row.count() == 1, f"expected one Bob row, got {bob_row.count()}"
        lock = bob_row.locator('[aria-label="Manager locked"]')
        assert lock.count() == 1, "Bob's manager is not locked"
        # The Apply above put Shots employees on top, so strict top-wins now feeds Bob from it.
        attribute_source = bob_row.locator('[data-testid="attribute-source-cell"]').inner_text()
        assert "Shots employees" in attribute_source, attribute_source
        print("  asserted Bob's manager lock badge and 'Attributes from' = Shots employees")
        shot(page, "82-identities-manager")

        # ---- 83. manager modal (locked) --------------------------------------------------------
        bob_row.locator('[data-testid="manager-cell"]').click()
        page.wait_for_selector('[data-testid="manager-save"]')
        page.wait_for_selector('[data-testid="manager-unlock"]')
        # Footer labels never wrap: each is a single text line and not clipped.
        footer_lines = page.evaluate(
            "() => ['manager-unlock', 'manager-save'].map(id => {"
            ' const b = document.querySelector(`[data-testid="${id}"]`);'
            " const r = document.createRange(); r.selectNodeContents(b);"
            " return new Set([...r.getClientRects()].map(x => Math.round(x.top))).size; })"
        )
        assert footer_lines == [1, 1], footer_lines
        print("  asserted manager footer labels each on one line")
        expect_text(page, "Locked — sync keeps this manager", "manager modal lock badge")
        shot(page, "83-manager-modal")
        page.get_by_role("button", name="Close").click()
        page.wait_for_selector('[role="dialog"]', state="detached")
        page.wait_for_timeout(400)

        # ---- 81. identity provenance card -------------------------------------------------------
        bob_row.locator("td").first.click()
        page.wait_for_selector('[data-testid="provenance-card"]')
        page.wait_for_timeout(500)
        provenance = page.locator('[data-testid="provenance-card"]').inner_text()
        lowered = provenance.lower()
        assert "shots employees" in lowered, provenance
        assert "manager" in lowered and "set by hand (locked)" in provenance, provenance
        print("  asserted provenance card names the attribute source and the locked manager")
        scroll_modal_to(page, '[data-testid="provenance-card"]')
        shot(page, "81-identity-provenance")

        # ---- 84. source settings: owner + technician -------------------------------------------
        page.goto(f"{BASE}/sources/{seeded['source_a']['id']}")
        page.get_by_role("tab", name="Settings").click()
        owner = page.locator('[data-testid="source-owner"]')
        technician = page.locator('[data-testid="source-technician"]')

        def selected_label(locator):
            return locator.evaluate("s => (s.options[s.selectedIndex] || {}).text || ''")

        page.wait_for_function(
            """() => ['source-owner', 'source-technician'].every(
                 id => { const s = document.querySelector(`[data-testid=${id}]`);
                         return s && s.value && s.options[s.selectedIndex]; })"""
        )
        owner_label = selected_label(owner)
        tech_label = selected_label(technician)
        assert "Frank" in owner_label and "Frank" in tech_label, (owner_label, tech_label)
        print(f"  asserted source owner='{owner_label}' technician='{tech_label}'")
        scroll_modal_to(page, '[data-testid="source-owner"]')
        shot(page, "84-source-owner-technician")

        # ---- 85. routing settings card ----------------------------------------------------------
        page.goto(f"{BASE}/settings")
        page.wait_for_selector('[data-testid="routing-card"]')
        card = page.locator('[data-testid="routing-card"]')
        expect_text(page, "Default technician", "routing card default technician")
        expect_text(page, "Allow self-review", "routing card self-review toggle")
        page.wait_for_timeout(600)
        tester = card.locator("div.border-dashed", has_text="Try a route")
        tester.locator("select").nth(0).select_option("technician")
        tester.locator("select").nth(1).select_option(str(seeded["bob"]["id"]))
        tester.get_by_role("button", name="Resolve").click()
        page.wait_for_selector('[data-testid="route-preview-result"]', timeout=15_000)
        result = page.locator('[data-testid="route-preview-result"]').inner_text()
        assert "Frank" in result, f"the preview did not resolve to the technician: {result}"
        # Roles read as labels with a space after the badge, never raw keys glued to "tried:".
        assert " as Technician tried: Technician" in result, result
        print(f"  asserted route preview: {result.splitlines()[0][:90]}")
        scroll_modal_to(page, '[data-testid="routing-card"]')
        shot(page, "85-routing-settings")

        # ---- 86/87. policy + template tabs ------------------------------------------------------
        page.click('[data-testid="email-configure"]')
        page.wait_for_selector('[role="dialog"]')
        page.get_by_role("tab", name="Reminders & escalation").click()
        page.wait_for_selector('[data-testid="policy-row-certification_review_pending"]')
        expect_text(page, "Certification review pending", "policy table has the review-pending row")
        policy_rows = page.locator('[data-testid^="policy-row-"]')
        assert policy_rows.count() == 9, f"expected 9 policy rows, got {policy_rows.count()}"
        # Scroll so the LAST row sits wholly above the footer; the review saw only 8 rows.
        scroll_modal_by(page, '[data-testid="policy-row-remediation_still_present"]', "bottom")
        assert_fully_inside(
            page,
            '[data-testid="policy-row-remediation_still_present"]',
            MODAL_BODY,
            "the 9th (last) policy row",
        )
        print("  asserted all 9 policy rows rendered; the last one is fully above the footer")
        # No horizontal scrolling at 1440: the Actions column (Save / Reset) must be in view.
        # One-line headers "Stop after" / "Escalate" keep the table narrower than the modal body.
        policy_overflow = page.evaluate(
            """() => {
              const key = 'policy-row-certification_review_pending';
              const row = document.querySelector(`[data-testid="${key}"]`);
              const wrap = row && row.closest('.overflow-x-auto');
              return wrap ? wrap.scrollWidth - wrap.clientWidth : null;
            }"""
        )
        assert policy_overflow is not None and policy_overflow <= 0, (
            f"the policy table needs horizontal scrolling ({policy_overflow}px)"
        )
        print("  asserted the policy table has no horizontal overflow (Actions column in view)")
        shot(page, "86-policies-tab")
        page.get_by_role("tab", name="Message templates").click()
        page.wait_for_selector('[data-testid="template-row-certification_review_pending"]')
        subject = page.locator(
            '[data-testid="template-subject-certification_review_pending"]'
        ).input_value()
        print(f"  asserted review_pending template subject: '{subject}'")
        # Captions are readable labels; the placeholder list is the backend catalogue, not a copy.
        caption = page.locator('[data-testid="template-label-remediation_open"]').inner_text()
        assert caption == "Remediation task open", caption
        chip_nodes = page.locator('[data-testid="template-placeholders"] > [data-testid]')
        chips = [node.get_attribute("data-testid") for node in chip_nodes.all()]
        assert "placeholder-pending_count" in chips and len(chips) == 10, chips
        chip = page.locator('[data-testid="placeholder-pending_count"]')
        assert chip.get_attribute("title") == "Items still waiting"
        print(f"  asserted {len(chips)} placeholder chips incl. {{pending_count}}; {caption!r}")
        template_rows = page.locator('[data-testid^="template-row-"]')
        assert template_rows.count() == 9, f"expected 9 template cards, got {template_rows.count()}"
        # Scroll the LAST card (not the whole panel) so it is wholly above the footer.
        last_card = '[data-testid="template-row-remediation_still_present"]'
        scroll_modal_by(page, last_card, "bottom")
        assert_fully_inside(
            page, last_card, MODAL_BODY, "the last template card (remediation still present)"
        )
        save_box = box_gap(
            page, '[data-testid="template-save-remediation_still_present"]', MODAL_BODY, "bottom"
        )
        assert save_box is not None and save_box >= 0, (
            f"the last card's Save button is sliced (gap={save_box})"
        )
        print("  asserted the last template card's Save/Undo are inside the modal body")
        shot(page, "87-templates-tab")
        page.get_by_role("button", name="Close").click()
        page.wait_for_selector('[role="dialog"]', state="detached")
        page.wait_for_timeout(400)

        # ---- 88/89/91. as Alice: locked banner + reassign modal; as Frank: my tasks -------------
        login(page, "shots_alice", USER_PASSWORD)
        page.goto(f"{BASE}/campaigns/{seeded['campaign_id']}")
        # The tab's accessible name carries its count badge ("Review queue 3"), so match on text.
        page.locator('[role="tab"]', has_text="Review queue").click()
        page.wait_for_selector('[data-testid="item-locked-badge"]', timeout=20_000)
        locked_badges = page.locator('[data-testid="item-locked-badge"]')
        assert locked_badges.count() >= 1, "no locked badge in the queue"
        print(f"  asserted the queue shows {locked_badges.count()} locked item badge(s)")
        # The API refuses the self-review; the page turns that refusal into the banner.
        locked_row = page.locator("tr", has=page.locator('[data-testid="item-locked-badge"]')).first
        locked_row.get_by_role("button", name="Approve").click()
        page.wait_for_selector('[data-testid="locked-banner"]', timeout=20_000)
        expect_text(page, "This item is about you", "locked banner")
        shot(page, "88-campaign-locked-banner")
        page.click('[data-testid="locked-reassign"]')
        page.wait_for_selector('[data-testid="reassign-submit"]')
        page.select_option('[data-testid="reassign-role"]', "technician")
        type_reason(
            page,
            '[role="dialog"] textarea[placeholder*="reassigned"]',
            "I cannot review my own access; the technician should handle it.",
        )
        shot(page, "89-reassign-modal")
        page.get_by_role("button", name="Close").click()
        page.wait_for_selector('[role="dialog"]', state="detached")
        page.wait_for_timeout(400)

        # ---- 90. approvals tab (admin) ---------------------------------------------------------
        # 0.9.0 split the page into tabs; the override rows with Approve / Reject live under
        # "Overrides" (the default tab is "My approvals").
        login(page, "admin", ADMIN_PASSWORD)
        page.goto(f"{BASE}/approvals")
        page.wait_for_selector('[role="tab"]', timeout=20_000)
        page.get_by_role("tab", name="Overrides").click()
        page.wait_for_selector('[data-testid="override-approve"]', timeout=20_000)
        expect_text(page, "Alice Manager", "approvals lists Alice's request")
        stamps = page.locator('[data-testid="override-requested-at"]')
        wrapped = stamps.evaluate_all(
            "nodes => nodes.filter(n => { const r = document.createRange();"
            " r.selectNodeContents(n); return r.getClientRects().length > 1; }).length"
        )
        assert stamps.count() > 0 and wrapped == 0, (stamps.count(), wrapped)
        print(f"  asserted {stamps.count()} Requested timestamps each on one line")
        # The count pill shares the tab label's baseline (items-baseline), so the digit's
        # text box bottom equals the label's.
        gap = page.evaluate(TAB_PILL_BASELINE_GAP_JS)
        assert gap and max(gap) <= 0.5, gap
        shot(page, "90-approvals-tab")

        # ---- 92/93. remediation admin page + task ----------------------------------------------
        page.goto(f"{BASE}/remediation")
        page.wait_for_selector(f'a[href="/remediation/{seeded["task_id"]}"]')
        page.wait_for_selector('[data-testid="remediation-status-filter"]')
        page.click('[data-testid="remediation-chip-open"]')
        page.wait_for_timeout(500)
        page.wait_for_selector('[data-testid="remediation-export"]')
        shot(page, "92-remediation-page")
        page.goto(f"{BASE}/remediation/{seeded['task_id']}")
        page.wait_for_selector('[data-testid="task-mark-done"]')
        expect_text(page, "What to remove", "task detail: what to remove")
        expect_text(page, "Why", "task detail: why")
        # Each account row leads with a name the technician recognises, then says
        # which system it is on — not a bare connector row id.
        account_row = page.locator('[data-testid="task-accounts"] li').first
        label = page.locator('[data-testid="task-account-label"]').first.inner_text()
        detail = account_row.locator("p").first.inner_text()
        assert label != "" and not label.isdigit(), label
        assert detail.startswith("native ID ") and " on " in detail, detail
        print(f"  asserted account row: {label!r} / {detail!r}")
        shot(page, "93-remediation-task")

        # ---- 91/94. as Frank: my tasks + the bell -----------------------------------------------
        login(page, "shots_frank", USER_PASSWORD)
        page.goto(f"{BASE}/my-tasks")
        page.wait_for_selector('[data-testid^="my-task-done-"]')
        expect_text(page, "Remediation tasks", "my tasks lists remediation tasks")
        shot(page, "91-my-tasks")
        page.click('[data-testid="notification-bell-button"]')
        page.wait_for_selector('[data-testid="notification-bell-dropdown"]')
        page.wait_for_timeout(500)
        dropdown = page.locator('[data-testid="notification-bell-dropdown"]').inner_text()
        assert "Notification" in dropdown or "notification" in dropdown, dropdown
        lines = [line for line in dropdown.splitlines() if line.strip()]
        print(f"  asserted bell dropdown: {lines[1][:90] if len(lines) > 1 else lines[0][:90]}")
        # The list is a max-h-80 scroller: scroll it to the end so the LAST item is whole.
        bell_root = '[data-testid="notification-bell-dropdown"]'
        bell_items = bell_root + ' [data-testid^="notification-item-"]'
        bell_list = bell_root + " .overflow-y-auto"
        page.evaluate(
            "sel => { const list = document.querySelector(sel);"
            " if (list) list.scrollTop = list.scrollHeight; }",
            bell_list,
        )
        page.wait_for_timeout(300)
        assert page.locator(bell_items).count() >= 1, "the bell needs at least one notification"
        last_item = page.evaluate(
            "sel => { const nodes = [...document.querySelectorAll(sel)];"
            " if (!nodes.length) return 0;"
            " const n = nodes[nodes.length - 1]; n.setAttribute('data-last-item', '1');"
            " return n.innerText.split('\\n').length; }",
            bell_items,
        )
        assert last_item == 3, (
            f"the last notification should show title, body and timestamp ({last_item} lines)"
        )
        assert_fully_inside(page, '[data-last-item="1"]', bell_list, "the last notification")
        print("  asserted the last notification is whole: title, body and timestamp in view")
        shot(page, "94-notification-bell")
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
    assert not console_errors, f"{len(console_errors)} console error(s)"
    assert not api_failures, f"{len(api_failures)} failed API response(s)"
    print("\nPhase H screenshots 80–94 captured; no console errors, no failed API responses.")


if __name__ == "__main__":
    main()
