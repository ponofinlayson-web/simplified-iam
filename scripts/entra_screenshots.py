#!/usr/bin/env python3
"""Capture Phase C (Microsoft Entra ID) screenshots into docs/screenshots/.

Uses Playwright + system Chromium.

Prerequisites: the stack up with the mock tenant overlay
(`docker compose -f docker-compose.yml -f compose.mock-entra.yml up -d --build`) and
`scripts/live_entra_smoke.py` already run, so a synced Entra source and an OIDC session exist.

    uv venv /tmp/pw && uv pip install --python /tmp/pw/bin/python playwright
    /tmp/pw/bin/python scripts/entra_screenshots.py [base_url]
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8095").rstrip("/")
OUT = Path(__file__).resolve().parent.parent / "docs" / "screenshots"
CHROMIUM = "/usr/bin/chromium"
NEW_PASSWORD = "Admin-Pass-2026!"
OUT.mkdir(parents=True, exist_ok=True)


def shot(page: Page, name: str) -> None:
    page.wait_for_timeout(700)
    page.screenshot(path=str(OUT / f"{name}.png"), full_page=False)
    print(f"  saved {name}.png")


def login(page: Page, username: str, password: str) -> None:
    page.fill("input[autocomplete=username]", username)
    page.fill("input[autocomplete=current-password]", password)
    page.keyboard.press("Enter")
    page.wait_for_timeout(2400)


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
        page.wait_for_timeout(2400)
        if "/login" in page.url:
            login(page, "admin", NEW_PASSWORD)
    page.wait_for_selector("text=Dashboard", timeout=20_000)


def _mock_ip() -> str | None:
    """Container IP of the mock tenant (compose network only, no host port)."""
    import subprocess

    try:
        out = subprocess.run(
            [
                "sudo",
                "-n",
                "docker",
                "inspect",
                "-f",
                "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}",
                "simplified-iam-mock-entra",
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None


def run() -> None:
    with sync_playwright() as p:
        args = ["--no-sandbox"]
        # The browser runs on the host, where the compose service name does not resolve; map it
        # to the container IP so the real authorize round trip completes.
        mock_ip = _mock_ip()
        if mock_ip:
            args.append(f"--host-resolver-rules=MAP mock-entra {mock_ip}")
        browser = p.chromium.launch(executable_path=CHROMIUM, args=args)
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
        page = ctx.new_page()
        page.set_default_timeout(30_000)

        # --- Login screen with the Microsoft button -----------------------------
        page.goto(f"{BASE}/login")
        page.wait_for_selector("input[autocomplete=username]")
        page.wait_for_selector("text=Sign in with Microsoft")
        page.wait_for_timeout(1500)
        shot(page, "31-login-microsoft-button")

        login_admin(page)

        # --- Entra wizard, connection step -------------------------------------
        page.goto(f"{BASE}/sources/new")
        page.wait_for_selector("text=Step 1 of 5")
        page.locator("main button", has_text="Microsoft Entra ID").click()
        page.get_by_role("button", name="Continue").click()
        page.wait_for_selector("text=Step 2 of 5")
        page.fill("input[placeholder='Contoso production tenant']", "contoso-entra")
        tenant = "input[placeholder='00000000-0000-0000-0000-000000000000']"
        page.fill(f"{tenant} >> nth=0", "contoso.onmicrosoft.com")
        page.fill(f"{tenant} >> nth=1", "00000000-0000-0000-0000-0000000000001111")
        page.fill("input[placeholder='Value of the app registration secret']", "mock-entra-secret")
        page.evaluate("document.querySelector('main').scrollTo(0, 0)")
        page.wait_for_timeout(400)
        shot(page, "32-entra-wizard-connection")

        # --- Advanced options: graph base, authority, paging, group/app roles ---
        page.fill(
            "input[placeholder='https://graph.microsoft.com/v1.0']", "http://mock-entra:8080/v1.0"
        )
        page.fill(
            "input[placeholder='https://login.microsoftonline.com/{tenant}/v2.0']",
            "http://mock-entra:8080/{tenant}/v2.0",
        )
        page.wait_for_timeout(400)
        shot(page, "33-entra-wizard-advanced")

        page.get_by_role("button", name="Continue").click()
        page.wait_for_selector("text=Step 3 of 5")
        page.get_by_role("button", name="Continue").click()
        page.wait_for_selector("text=Step 4 of 5", timeout=20_000)
        page.get_by_role("button", name="Continue").click()
        page.wait_for_selector("text=Step 5 of 5", timeout=20_000)
        page.get_by_role("button", name="Test configuration").click()
        page.wait_for_timeout(3500)
        shot(page, "34-entra-wizard-review-test")

        # --- Sources list and the synced Entra source detail --------------------
        page.goto(f"{BASE}/sources")
        page.wait_for_timeout(2000)
        shot(page, "35-sources-entra-cards")

        page.get_by_role("link", name="contoso-entra").first.click()
        page.wait_for_timeout(2200)
        shot(page, "36-entra-source-detail-overview")
        page.get_by_role("tab", name="Accounts").click()
        page.wait_for_timeout(1400)
        shot(page, "37-entra-source-accounts")
        page.get_by_role("tab", name="Entitlements").click()
        page.wait_for_timeout(1400)
        shot(page, "38-entra-source-entitlements")

        # --- Identity profile auth mode ----------------------------------------
        page.goto(f"{BASE}/identities/profiles")
        page.wait_for_timeout(1800)
        page.locator("table tbody tr button").first.click()
        page.wait_for_timeout(1400)
        # The Field wrapper renders a bare <label> without htmlFor, so target the select by
        # its visible option text instead of by label.
        page.locator("select", has_text="Microsoft Entra ID").first.select_option("entra_oidc")
        page.wait_for_timeout(500)
        shot(page, "39-identity-profile-entra-mode")

        # --- Microsoft single sign-on end to end --------------------------------
        # The stub consent page auto-approves alice@contoso.example, so clicking the button
        # lands on the SPA callback and then the dashboard. The callback view redirects home as
        # soon as the session loads, so hold /api/auth/me briefly to capture it.
        ctx.clear_cookies()
        page.goto(f"{BASE}/login")
        page.wait_for_selector("text=Sign in with Microsoft")

        def hold_session(route):
            time.sleep(1.5)
            route.continue_()

        page.route("**/api/auth/me", hold_session)
        page.get_by_role("link", name="Sign in with Microsoft").click()
        page.wait_for_url("**/auth/entra/callback", timeout=40_000)
        page.wait_for_selector("text=Finishing sign-in", timeout=20_000)
        shot(page, "40-entra-callback-finishing")
        page.unroute("**/api/auth/me", hold_session)
        page.wait_for_selector("text=Dashboard", timeout=40_000)
        page.wait_for_timeout(2200)
        shot(page, "41-entra-sso-alice-dashboard")

        browser.close()


if __name__ == "__main__":
    run()
