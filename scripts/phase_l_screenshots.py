#!/usr/bin/env python3
"""Phase L UI walkthrough + screenshots (180–189) with Playwright + system Chromium.

Seeds a delimited-file source whose identity profile maps ``lifecycle_state <- status`` and
runs two syncs so the volume holds every lifecycle event type (joiner, mover, leaver,
access_granted, access_removed), then captures:

    180-lifecycle-events            the global lifecycle events page
    181-lifecycle-events-filtered   the events page filtered to leavers
    182-automation-rules            the automation rules list
    183-automation-editor-new       the rule editor (new, notify)
    184-automation-editor-condition the department condition value
    185-automation-editor-action    the mark action target + value pickers
    186-automation-editor-request   the create-access-request action profile picker
    187-automation-editor-dryrun    the live dry-run panel with matches
    188-identity-timeline           an identity's merged timeline (events + audit)
    189-lifecycle-events-dark       the events page in dark mode

Run from the host against a running stack: ``python3 scripts/phase_l_screenshots.py
http://localhost:8096`` (pass the base URL as argv[1] — it is read at import time). It never
overwrites 170–179 (Phase O) and never rotates the admin password (admin/admin must work).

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
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8095").rstrip("/")
OUT = Path(__file__).resolve().parent.parent / "docs" / "screenshots"
CHROMIUM = "/usr/bin/chromium"
ADMIN_PASSWORD = "admin"
DOMAIN = "l-shots.example.com"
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


def upload_csv(source_id: int, csv_body: str) -> int:
    boundary = "----sialshots"
    body = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="file"; filename="l-shots.csv"\r\n'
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


PROFILE_MAPPINGS = [
    {"identity_attr": "username", "source_attr": "email"},
    {"identity_attr": "email", "source_attr": "email"},
    {"identity_attr": "display_name", "source_attr": "name"},
    {"identity_attr": "department", "source_attr": "department"},
    {"identity_attr": "lifecycle_state", "source_attr": "status"},
]

CSV_V1 = (
    "id,name,email,department,groups,status\n"
    f"1,Alice Active,alice@{DOMAIN},Engineering,admins,active\n"
    f"2,Bob Leaving,bob@{DOMAIN},Sales,finance,active\n"
)
CSV_V2 = (
    "id,name,email,department,groups,status\n"
    f"1,Alice Active,alice@{DOMAIN},Platform,admins,active\n"
    f"2,Bob Leaving,bob@{DOMAIN},Sales,,terminated\n"
)


def seed() -> dict:
    status, _ = api("POST", "/api/auth/login", {"username": "admin", "password": ADMIN_PASSWORD})
    assert status == 200, "admin/admin login failed (this script never rotates it)"
    status, source = api(
        "POST",
        "/api/sources",
        {
            "name": f"Phase L shots {os.getpid()}",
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
        },
    )
    assert status in (200, 201), f"source create: {status}"
    source_id = source["id"]

    status, profiles = api("GET", "/api/identity-profiles?limit=200")
    profile_rows = profiles.get("items", []) if isinstance(profiles, dict) else (profiles or [])
    profile = next((row for row in profile_rows if row.get("source_id") == source_id), None)
    assert profile is not None, "authoritative source auto-created no profile"
    status, _ = api(
        "PUT",
        f"/api/identity-profiles/{profile['id']}",
        {"attribute_mappings": PROFILE_MAPPINGS},
    )
    assert status == 200, f"profile mapping: {status}"

    assert upload_csv(source_id, CSV_V1) == 202, "CSV v1 upload failed"
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and identity_by_email(f"alice@{DOMAIN}") is None:
        time.sleep(0.5)
    assert upload_csv(source_id, CSV_V2) == 202, "CSV v2 upload failed"
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        status, events = api(
            "GET", f"/api/lifecycle/events?event_type=leaver&source_id={source_id}"
        )
        if status == 200 and (events or {}).get("total", 0) >= 1:
            break
        time.sleep(0.5)

    alice = identity_by_email(f"alice@{DOMAIN}")
    bob = identity_by_email(f"bob@{DOMAIN}")
    assert alice and bob, "seeded identities missing"

    for name, event_type, action, action_config in (
        ("L leaver notify", "leaver", "notify", {"template_event_key": "lifecycle_event"}),
        ("L mover mark", "mover", "mark", {"target": "is_active", "value": False}),
    ):
        status, _ = api(
            "POST",
            "/api/automation/rules",
            {
                "name": name,
                "event_type": event_type,
                "condition": "always",
                "condition_value": None,
                "action": action,
                "action_config": action_config,
                "enabled": True,
            },
        )
        assert status in (200, 201), f"rule create ({name}): {status}"

    return {"source": source, "alice": alice, "bob": bob}


def shot(page: Page, name: str, must: list[str]) -> None:
    for text in must:
        assert page.locator(f"text={text}").count() > 0, f"{name}: missing '{text}'"
    page.wait_for_timeout(700)
    page.screenshot(path=str(OUT / f"{name}.png"), full_page=False, animations="disabled")
    print(f"  saved {name}.png")


def control(page: Page, label: str):
    return page.locator(f"label:has-text('{label}')").locator("xpath=following-sibling::*[1]")


def login(page: Page) -> None:
    page.goto(f"{BASE}/login")
    page.wait_for_selector("input[autocomplete=username]")
    page.fill("input[autocomplete=username]", "admin")
    page.fill("input[autocomplete=current-password]", ADMIN_PASSWORD)
    page.keyboard.press("Enter")
    page.wait_for_timeout(2200)
    assert "/login" not in page.url, "admin login failed; admin/admin must remain"


def main() -> None:
    seeded = seed()
    print("seeded source + lifecycle events + rules")

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROMIUM, args=["--no-sandbox"])
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
        page = ctx.new_page()
        page.set_default_timeout(25_000)
        login(page)

        # --- 180. lifecycle events page -----------------------------------------------------
        page.goto(f"{BASE}/lifecycle")
        page.wait_for_selector('[data-testid="lifecycle-events-list"]', timeout=20_000)
        page.wait_for_selector("text=Joiner", timeout=20_000)
        shot(
            page,
            "180-lifecycle-events",
            ["Lifecycle events", "Joiner", "Leaver", "Access granted"],
        )

        # --- 181. filtered to leavers -------------------------------------------------------
        control(page, "Event type").select_option("leaver")
        page.wait_for_timeout(500)
        shot(page, "181-lifecycle-events-filtered", ["Lifecycle events", "Leaver"])
        control(page, "Event type").select_option("")

        # --- 182. automation rules list -----------------------------------------------------
        page.goto(f"{BASE}/automation")
        page.wait_for_selector('[data-testid="automation-rules-list"]', timeout=20_000)
        page.wait_for_selector("text=L leaver notify", timeout=20_000)
        shot(
            page,
            "182-automation-rules",
            ["Automation", "L leaver notify", "L mover mark", "Evaluate now"],
        )

        # --- 183. new rule editor (notify) --------------------------------------------------
        page.locator('[data-testid="automation-rule-new"]').click()
        page.wait_for_selector('[role="dialog"]', timeout=20_000)
        page.wait_for_selector("text=New automation rule", timeout=20_000)
        shot(
            page,
            "183-automation-editor-new",
            ["New automation rule", "Event type", "Condition", "Action"],
        )

        # --- 184. department condition ------------------------------------------------------
        control(page, "Condition").select_option("department")
        page.wait_for_selector("text=Departments", timeout=20_000)
        dept_input = control(page, "Departments")
        dept_input.fill("Engineering, Platform")
        # The value lives in the input, not a text node, so assert input_value() directly.
        assert dept_input.input_value() == "Engineering, Platform", "department value not set"
        shot(page, "184-automation-editor-condition", ["Departments"])

        # --- 185. mark action ----------------------------------------------------------------
        control(page, "Action").select_option("mark")
        page.wait_for_selector("text=Mark target", timeout=20_000)
        shot(
            page,
            "185-automation-editor-action",
            ["Mark target", "Lifecycle state", "New lifecycle state"],
        )

        # --- 186. create-access-request action ----------------------------------------------
        control(page, "Action").select_option("create_access_request")
        page.wait_for_selector("text=Access profile", timeout=20_000)
        shot(page, "186-automation-editor-request", ["Access profile"])

        # --- 187. live dry-run panel --------------------------------------------------------
        control(page, "Condition").select_option("always")
        control(page, "Action").select_option("notify")
        control(page, "Event type").select_option("access_granted")
        page.locator('[data-testid="automation-dry-run-trigger"]').click()
        page.wait_for_selector("text=unprocessed events match", timeout=20_000)
        page.wait_for_selector("text=notify lifecycle_event", timeout=20_000)
        shot(
            page,
            "187-automation-editor-dryrun",
            ["Dry run", "unprocessed events match", "notify lifecycle_event"],
        )
        page.get_by_role("button", name="Cancel").click()
        page.wait_for_selector('[role="dialog"]', state="detached")

        # --- 188. identity timeline (merged) ------------------------------------------------
        page.goto(f"{BASE}/identities/{seeded['alice']['id']}")
        page.get_by_role("tab", name="Timeline").click()
        page.wait_for_selector('[data-testid="identity-timeline"]', timeout=20_000)
        page.wait_for_selector("text=Joiner", timeout=20_000)
        shot(page, "188-identity-timeline", ["Timeline", "Joiner", "Mover", "audit"])

        # --- 189. lifecycle events dark mode ------------------------------------------------
        page.goto(f"{BASE}/lifecycle")
        page.wait_for_selector('[data-testid="lifecycle-events-list"]', timeout=20_000)
        page.get_by_role("button", name="Toggle theme").click()
        page.wait_for_function("document.documentElement.classList.contains('dark')")
        page.wait_for_timeout(500)
        shot(page, "189-lifecycle-events-dark", ["Lifecycle events", "Joiner", "Leaver"])
        page.get_by_role("button", name="Toggle theme").click()
        page.wait_for_function("!document.documentElement.classList.contains('dark')")

        browser.close()

    print("\n180–189 captured.")


if __name__ == "__main__":
    main()
