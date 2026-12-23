#!/usr/bin/env python3
"""Capture Phase A screenshots into docs/screenshots/ with Playwright + system Chromium.

Prerequisites: a running instance (default http://localhost:8095) whose admin is admin/admin
(a fresh dev container bootstraps it). Requires the `playwright` Python package, which is NOT a
project dependency; install it in a throwaway env:

    uv venv /tmp/pw && uv pip install --python /tmp/pw/bin/python playwright
    /tmp/pw/bin/python scripts/screenshots.py [base_url]

Uses the system Chromium (/usr/bin/chromium) so no browser download is needed.
"""

from __future__ import annotations

import sys
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8095").rstrip("/")
OUT = Path(__file__).resolve().parent.parent / "docs" / "screenshots"
CHROMIUM = "/usr/bin/chromium"
SAMPLE = Path(__file__).resolve().parent.parent / "sample-data" / "employees.csv"
NEW_PASSWORD = "Admin-Pass-2026!"
OUT.mkdir(parents=True, exist_ok=True)


def shot(page: Page, name: str) -> None:
    page.wait_for_timeout(500)
    page.screenshot(path=str(OUT / f"{name}.png"), full_page=False)
    print(f"  saved {name}.png")


def advance(page: Page, step: int) -> None:
    """Click Continue and wait until the wizard shows the requested step."""
    page.get_by_role("button", name="Continue").click()
    page.wait_for_selector(f"text=Step {step} of 5", timeout=15_000)


def login(page: Page, password: str) -> None:
    page.fill("input[autocomplete=username]", "admin")
    page.fill("input[autocomplete=current-password]", password)
    page.keyboard.press("Enter")
    page.wait_for_timeout(2000)


def run() -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROMIUM, args=["--no-sandbox"])
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
        page = ctx.new_page()
        page.set_default_timeout(20_000)

        # --- Login ---------------------------------------------------------------
        page.goto(f"{BASE}/login")
        page.wait_for_selector("input[autocomplete=username]")
        shot(page, "01-login")

        login(page, "admin")
        if "/change-password" in page.url:
            shot(page, "02-forced-password-change")
            page.fill("input[type=password] >> nth=0", "admin")
            page.fill("input[type=password] >> nth=1", NEW_PASSWORD)
            page.fill("input[type=password] >> nth=2", NEW_PASSWORD)
            page.keyboard.press("Enter")
            page.wait_for_timeout(2000)
            if "/login" in page.url:
                login(page, NEW_PASSWORD)
        elif "/login" in page.url:  # password already rotated on an earlier run
            login(page, NEW_PASSWORD)

        page.wait_for_selector("text=Dashboard")
        page.wait_for_timeout(1800)
        shot(page, "03-dashboard")

        # --- Dark mode -----------------------------------------------------------
        page.evaluate("document.documentElement.classList.add('dark')")
        shot(page, "04-dashboard-dark")
        page.evaluate("document.documentElement.classList.remove('dark')")

        # --- Sources -------------------------------------------------------------
        page.goto(f"{BASE}/sources")
        page.wait_for_timeout(1500)
        shot(page, "05-sources")

        # --- Source wizard, all five steps --------------------------------------
        page.goto(f"{BASE}/sources/new")
        page.wait_for_selector("text=Step 1 of 5")
        page.wait_for_timeout(800)
        shot(page, "06-wizard-step1-type")
        page.get_by_text("Delimited file").first.click()
        advance(page, 2)
        page.fill("input[placeholder='Corporate HR feed']", "Screenshot HR Feed")
        page.fill("input[placeholder='Nightly export from HR']", "HR system export (CSV)")
        page.set_input_files("input[type=file]", str(SAMPLE))
        page.wait_for_selector("text=columns detected", timeout=30_000)
        page.wait_for_timeout(500)
        shot(page, "07-wizard-step2-connection")
        advance(page, 3)
        page.wait_for_timeout(500)
        shot(page, "08-wizard-step3-mapping")
        advance(page, 4)
        page.wait_for_timeout(500)
        shot(page, "09-wizard-step4-correlation")
        advance(page, 5)
        page.wait_for_timeout(500)
        shot(page, "10-wizard-step5-review")
        page.get_by_role("button", name="Create source").click()
        page.wait_for_url("**/sources/*", timeout=40_000)
        page.wait_for_timeout(3000)
        page.keyboard.press("Escape")
        shot(page, "11-source-detail-overview")

        for label, name in (
            ("Accounts", "12-source-detail-accounts"),
            ("Correlation", "13-source-detail-correlation"),
            ("Sync", "14-source-detail-sync"),
        ):
            page.get_by_role("tab", name=label).click()
            page.wait_for_timeout(900)
            shot(page, name)

        # --- Identities ----------------------------------------------------------
        page.goto(f"{BASE}/identities")
        page.wait_for_timeout(1800)
        shot(page, "15-identities")
        page.locator("table tbody tr").first.click()
        page.wait_for_url("**/identities/*")
        page.wait_for_timeout(1800)
        shot(page, "16-identity-detail")

        # --- Entitlements --------------------------------------------------------
        page.goto(f"{BASE}/entitlements")
        page.wait_for_timeout(1800)
        shot(page, "17-entitlements")

        # --- Audit ---------------------------------------------------------------
        page.goto(f"{BASE}/audit")
        page.wait_for_timeout(1800)
        shot(page, "18-audit")

        browser.close()


if __name__ == "__main__":
    run()
