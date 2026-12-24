#!/usr/bin/env python3
"""Capture Phase B (LDAP / PTA) screenshots into docs/screenshots/.

Uses Playwright + system Chromium.

Prerequisites: a running instance (default http://localhost:8095) with the `directory` compose
profile up (glauth on ldap://localhost:13890), admin/admin, and the live LDAP smoke already run
(`scripts/live_ldap_smoke.py`) so a synced LDAP source and a PTA-enabled profile exist.

    uv venv /tmp/pw && uv pip install --python /tmp/pw/bin/python playwright
    /tmp/pw/bin/python scripts/ldap_screenshots.py [base_url]
"""

from __future__ import annotations

import sys
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8095").rstrip("/")
OUT = Path(__file__).resolve().parent.parent / "docs" / "screenshots"
CHROMIUM = "/usr/bin/chromium"
NEW_PASSWORD = "Admin-Pass-2026!"
OUT.mkdir(parents=True, exist_ok=True)


def shot(page: Page, name: str) -> None:
    page.wait_for_timeout(600)
    page.screenshot(path=str(OUT / f"{name}.png"), full_page=False)
    print(f"  saved {name}.png")


def login(page: Page, username: str, password: str) -> None:
    page.fill("input[autocomplete=username]", username)
    page.fill("input[autocomplete=current-password]", password)
    page.keyboard.press("Enter")
    page.wait_for_timeout(2200)


def login_admin(page: Page) -> None:
    """Log in as the bootstrap admin, handling a forced or already-done password rotation."""
    page.goto(f"{BASE}/login")
    page.wait_for_selector("input[autocomplete=username]")
    for password in ("admin", NEW_PASSWORD):
        login(page, "admin", password)
        if "/login" not in page.url:
            break
    if "/change-password" in page.url:
        page.fill("input[type=password] >> nth=0", "admin")
        page.fill("input[type=password] >> nth=1", NEW_PASSWORD)
        page.fill("input[type=password] >> nth=2", NEW_PASSWORD)
        page.keyboard.press("Enter")
        page.wait_for_timeout(2200)
        if "/login" in page.url:
            login(page, "admin", NEW_PASSWORD)
    page.wait_for_selector("text=Dashboard", timeout=20_000)


def run() -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROMIUM, args=["--no-sandbox"])
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
        page = ctx.new_page()
        page.set_default_timeout(25_000)

        # --- Login screen with the directory hint --------------------------------
        page.goto(f"{BASE}/login")
        page.wait_for_selector("input[autocomplete=username]")
        page.wait_for_timeout(1200)
        shot(page, "20-login-directory-hint")

        login_admin(page)

        # --- LDAP wizard, connection step ---------------------------------------
        page.goto(f"{BASE}/sources/new")
        page.wait_for_selector("text=Step 1 of 5")
        page.locator("main button", has_text="Active Directory").click()
        page.get_by_role("button", name="Continue").click()
        page.wait_for_selector("text=Step 2 of 5")
        page.fill("input[placeholder='Corporate directory']", "Corporate directory")
        page.fill("input[placeholder='directory']", "directory")
        page.fill("input[data-testid=ldap-bind-dn]", "cn=svc-iam,ou=svc,dc=corp,dc=example,dc=com")
        page.fill("input[data-testid=ldap-bind-password]", "iamsecret")
        page.fill("input[data-testid=ldap-base-dn]", "dc=corp,dc=example,dc=com")
        page.locator("[data-testid=ldap-flavour]").select_option("openldap")
        page.wait_for_timeout(400)
        shot(page, "21-ldap-wizard-connection")

        # --- Encryption control: StartTLS selected, CA field visible -------------
        page.locator("[data-testid=ldap-encryption]").select_option("start_tls")
        page.wait_for_timeout(400)
        shot(page, "22-ldap-wizard-starttls")

        page.locator("[data-testid=ldap-encryption]").select_option("ldaps")
        page.wait_for_timeout(400)
        page.get_by_role("button", name="Continue").click()
        page.wait_for_selector("text=Step 3 of 5")
        page.wait_for_timeout(400)
        shot(page, "23-ldap-wizard-accounts")

        page.get_by_role("button", name="Continue").click()
        page.wait_for_selector("text=Step 4 of 5")
        page.get_by_role("button", name="Continue").click()
        page.wait_for_selector("text=Step 5 of 5")
        page.get_by_role("button", name="Test configuration").click()
        page.wait_for_timeout(3000)
        shot(page, "24-ldap-wizard-review-test")

        page.goto(f"{BASE}/sources")
        page.wait_for_timeout(1800)
        shot(page, "25-sources-ldap-cards")

        # --- Source detail: directory config + accounts -------------------------
        page.get_by_role("link", name="corp-directory-ldaps").first.click()
        page.wait_for_timeout(2000)
        shot(page, "26-ldap-source-detail-overview")
        page.get_by_role("tab", name="Accounts").click()
        page.wait_for_timeout(1200)
        shot(page, "27-ldap-source-accounts")

        # --- Identity profile auth settings -------------------------------------
        page.goto(f"{BASE}/identities/profiles")
        page.wait_for_timeout(1800)
        shot(page, "28-identity-profiles")
        page.locator("table tbody tr button").first.click()
        page.wait_for_timeout(1200)
        shot(page, "29-identity-profile-auth")

        # --- PTA login as a directory user --------------------------------------
        page.goto(f"{BASE}/login")
        page.wait_for_timeout(800)
        page.evaluate("document.cookie = 'sia_session=; Max-Age=0; path=/'")
        ctx.clear_cookies()
        page.goto(f"{BASE}/login")
        page.wait_for_selector("input[autocomplete=username]")
        login(page, "jdoe", "jdoepass")
        page.wait_for_timeout(2200)
        shot(page, "30-pta-login-jdoe-dashboard")

        browser.close()


if __name__ == "__main__":
    run()
