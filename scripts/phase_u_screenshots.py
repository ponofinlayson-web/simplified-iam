#!/usr/bin/env python3
"""Phase U UI walkthrough + screenshots (200–206) with Playwright + system Chromium.

Seeds a small authoritative file source (three identities + a couple of groups) so the global
search, saved-view and bulk-action shots have real rows, then captures:

    200-global-search        the grouped search dropdown (identities / accounts / entitlements)
    201-saved-views          the Identities "Saved views" dropdown with a saved view
    202-bulk-actions         the Identities bulk bar (checkbox column + Enable / Disable)
    203-shortcuts-overlay    the "?" keyboard-shortcuts dialog
    204-timezone-picker      the Settings → Localization time zone picker
    205-language-menu        the user menu with the language switcher
    206-global-search-dark   the grouped search dropdown in dark mode

Run from the host against a running stack: ``python3 scripts/phase_u_screenshots.py
http://localhost:8104`` (the base URL is read at import time). It never overwrites ≤ 199 and
never rotates the admin password (admin/admin must keep working).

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
DOMAIN = "u-shots.example.com"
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
    boundary = "----sianushots"
    body = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="file"; filename="u-shots.csv"\r\n'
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


def csv_body() -> str:
    return (
        "id,name,email,department,groups\n"
        f"1,Alice Manager,alice@{DOMAIN},Engineering,engineering;admins\n"
        f"2,Bob Worker,bob@{DOMAIN},Engineering,engineering\n"
        f"3,Carol Owner,carol@{DOMAIN},Sales,sales\n"
    )


def seed() -> None:
    status, _ = api("POST", "/api/auth/login", {"username": "admin", "password": ADMIN_PASSWORD})
    assert status == 200, "admin/admin login failed (this script never rotates it)"
    status, source = api(
        "POST",
        "/api/sources",
        {
            "name": f"Phase U shots {os.getpid()}",
            "source_type": "delimited_file",
            "is_authoritative": True,
            "connector_config": {
                "delimiter": ",",
                "has_header": True,
                "multi_value_sep": ";",
                "columns": ["id", "name", "email", "department", "groups"],
                "mapping": {
                    "native_id": "id",
                    "account_name": "email",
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
    assert upload_csv(source_id, csv_body()) == 202, "CSV upload failed"

    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and identity_by_email(f"alice@{DOMAIN}") is None:
        time.sleep(0.5)
    assert identity_by_email(f"alice@{DOMAIN}"), "seeded identities missing"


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


def shot(page: Page, name: str, must: list[str]) -> None:
    scroll_main_top(page)
    for text in must:
        page.wait_for_selector(f"text={text}", timeout=20_000)
    page.wait_for_timeout(700)
    page.screenshot(path=str(OUT / f"{name}.png"), full_page=False, animations="disabled")
    print(f"  saved {name}.png")


def toggle_dark(page: Page) -> None:
    page.get_by_role("button", name="Toggle theme").click()
    page.wait_for_function("document.documentElement.classList.contains('dark')")
    page.wait_for_timeout(500)


def search_for(page: Page, query: str) -> None:
    box = page.get_by_role("combobox", name="Global search")
    box.click()
    box.fill(query)
    page.wait_for_selector('[role="listbox"]', timeout=20_000)


def main() -> None:
    seed()
    print("seeded source + identities")

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROMIUM, args=["--no-sandbox"])
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
        page = ctx.new_page()
        page.set_default_timeout(25_000)

        # --- 200. global search (grouped) -------------------------------------------
        login(page, "admin", ADMIN_PASSWORD)
        page.goto(f"{BASE}/")
        page.wait_for_selector('[data-testid="kpi-open-requests"]', timeout=20_000)
        search_for(page, "ali")
        shot(
            page,
            "200-global-search",
            ["Identities", "Accounts", "Alice Manager", "alice@u-shots.example.com"],
        )
        page.keyboard.press("Escape")
        page.wait_for_selector('[role="listbox"]', state="detached")

        # --- 201. saved views dropdown ----------------------------------------------
        page.goto(f"{BASE}/identities")
        page.wait_for_selector('[data-testid="saved-views-button"]', timeout=20_000)
        page.locator('[data-testid="saved-views-button"]').click()
        page.wait_for_selector('[data-testid="saved-views-save"]', timeout=20_000)
        page.locator('[data-testid="saved-views-save"]').click()
        name = page.get_by_role("textbox", name="View name")
        name.fill("Engineering identities")
        page.get_by_role("button", name="Save", exact=True).click()
        page.wait_for_timeout(500)
        shot(
            page,
            "201-saved-views",
            ["Saved views", "Engineering identities"],
        )
        page.keyboard.press("Escape")

        # --- 202. bulk actions (checkbox column + bulk bar) -------------------------
        page.locator('[data-testid="select-row"]').nth(0).check()
        page.locator('[data-testid="select-row"]').nth(1).check()
        page.wait_for_selector('[aria-label="Bulk actions"]', timeout=20_000)
        shot(
            page,
            "202-bulk-actions",
            ["2 selected", "Enable", "Disable"],
        )
        page.locator('[aria-label="Bulk actions"]').get_by_role("button", name="Clear").click()

        # --- 203. keyboard shortcuts overlay ----------------------------------------
        page.keyboard.press("?")
        page.wait_for_selector('[role="dialog"]', timeout=20_000)
        shot(
            page,
            "203-shortcuts-overlay",
            ["Keyboard shortcuts", "Focus search", "Go to"],
        )
        page.keyboard.press("Escape")
        page.wait_for_selector('[role="dialog"]', state="detached")

        # --- 204. timezone picker ----------------------------------------------------
        page.goto(f"{BASE}/settings")
        page.wait_for_selector('[data-testid="timezone-select"]', timeout=20_000)
        page.locator('[data-testid="timezone-select"]').select_option("Europe/Paris")
        assert page.locator('[data-testid="timezone-select"]').input_value() == "Europe/Paris"
        shot(
            page,
            "204-timezone-picker",
            ["Default time zone", "Default language"],
        )
        # Reset to UTC so a re-run stays deterministic.
        page.locator('[data-testid="timezone-select"]').select_option("UTC")

        # --- 205. language menu ------------------------------------------------------
        page.locator('[data-testid="topbar-avatar"]').click()
        page.wait_for_selector('[role="menu"]', timeout=20_000)
        shot(
            page,
            "205-language-menu",
            ["Language", "English", "Sign out"],
        )
        page.keyboard.press("Escape")

        # --- 206. global search (dark) ----------------------------------------------
        toggle_dark(page)
        page.goto(f"{BASE}/")
        page.wait_for_selector('[data-testid="kpi-open-requests"]', timeout=20_000)
        search_for(page, "eng")
        shot(
            page,
            "206-global-search-dark",
            ["Entitlements", "engineering"],
        )

        browser.close()
    print("Phase U screenshots done")


if __name__ == "__main__":
    main()
