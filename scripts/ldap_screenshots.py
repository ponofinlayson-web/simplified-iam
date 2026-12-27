#!/usr/bin/env python3
"""Capture Phase B (LDAP / PTA) screenshots into docs/screenshots/.

Uses Playwright + system Chromium.

Prerequisites: a running instance (default http://localhost:8095) with the `directory` compose
profile up (glauth on ldap://localhost:13890), admin/admin, and the live LDAP smoke already run
(`scripts/live_ldap_smoke.py`) so a synced LDAP source and a PTA-enabled profile exist.

    uv venv /tmp/pw && uv pip install --python /tmp/pw/bin/python playwright
    /tmp/pw/bin/python scripts/ldap_screenshots.py [base_url] [--only 30,41]

`--only` names the shots to capture (the other steps are skipped). `SIA_BROWSER_ARGS` holds extra
Chromium flags: a browser inside a container beside a host-published stack runs with BASE at its
public origin (http://localhost:8095, where the single sign-on callback returns) and
`SIA_BROWSER_ARGS="--host-resolver-rules=MAP localhost host.docker.internal"` so that origin
reaches the stack - a plain localhost in that container is some other process.
"""

from __future__ import annotations

import os
import shlex
import sys
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

BASE = (next((a for a in sys.argv[1:] if not a.startswith("--")), "http://localhost:8095")).rstrip(
    "/"
)
# `--only 30,41`: capture just the named shots; the other steps are skipped (they only navigate).
ONLY = (
    {int(n) for n in sys.argv[sys.argv.index("--only") + 1].split(",")}
    if "--only" in sys.argv
    else None
)
# Chromium flags beyond --no-sandbox. A browser inside a container beside a stack that is published
# on the host's localhost:8095 must keep BASE=http://localhost:8095 (the single sign-on callback
# returns to that origin) and map the name to the host: SIA_BROWSER_ARGS="--host-resolver-rules=MAP
# localhost host.docker.internal". A plain localhost in such a container is NOT the stack.
OUT = Path(__file__).resolve().parent.parent / "docs" / "screenshots"
CHROMIUM = "/usr/bin/chromium"
NEW_PASSWORD = "Admin-Pass-2026!"
OUT.mkdir(parents=True, exist_ok=True)


def _browser_args() -> list[str]:
    """--no-sandbox plus the Chromium flags in SIA_BROWSER_ARGS (whitespace-separated). A token
    that does not start with "--" continues the previous flag, so a shell-quoted
    `--host-resolver-rules=MAP localhost host` stays one argument (Playwright refuses a bare
    hostname as "a page to be opened", Chromium wants the whole rule in one argument)."""
    args: list[str] = []
    for token in shlex.split(os.environ.get("SIA_BROWSER_ARGS", "")):
        if token.startswith("--") or not args:
            args.append(token)
        else:
            args[-1] = f"{args[-1]} {token}"
    return ["--no-sandbox", *args]


BROWSER_ARGS = _browser_args()


def want(*numbers: int) -> bool:
    return ONLY is None or any(number in ONLY for number in numbers)


def wait_loaded(page: Page, heading: str) -> None:
    """Wait for the page heading and until no skeleton pulse is left, then let the view settle."""
    page.wait_for_selector(f"text={heading}", timeout=40_000)
    page.wait_for_function(
        "document.querySelectorAll('.animate-pulse').length === 0", timeout=30_000
    )
    page.wait_for_timeout(800)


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


def shot(page: Page, name: str) -> None:
    page.wait_for_timeout(600)
    settle_overlay(page)
    page.screenshot(path=str(OUT / f"{name}.png"), full_page=False, animations="disabled")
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
        browser = p.chromium.launch(executable_path=CHROMIUM, args=BROWSER_ARGS)
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
        page = ctx.new_page()
        page.set_default_timeout(25_000)

        if want(*range(20, 30)):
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
            page.fill(
                "input[data-testid=ldap-bind-dn]", "cn=svc-iam,ou=svc,dc=corp,dc=example,dc=com"
            )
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
        # A directory user signs in with the reviewer role and lands on My reviews (the router's
        # home for the role); wait for the queue to load, not just for the shell.
        if want(30):
            page.goto(f"{BASE}/login")
            page.wait_for_timeout(800)
            page.evaluate("document.cookie = 'sia_session=; Max-Age=0; path=/'")
            ctx.clear_cookies()
            page.goto(f"{BASE}/login")
            page.wait_for_selector("input[autocomplete=username]")
            login(page, "jdoe", "jdoepass")
            wait_loaded(page, "My reviews")
            shot(page, "30-pta-login-jdoe-reviews")

        browser.close()


if __name__ == "__main__":
    run()
