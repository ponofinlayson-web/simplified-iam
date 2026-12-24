#!/usr/bin/env python3
"""Capture Phase D (generic Web API sources) screenshots into docs/screenshots/.

Prerequisites: the stack up with the demo API overlay
(`docker compose -f docker-compose.yml -f compose.demo-api.yml up -d --build`).

    uv venv /tmp/pw && uv pip install --python /tmp/pw/bin/python playwright
    /tmp/pw/bin/python scripts/webapi_screenshots.py [base_url] [admin_password]
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8095").rstrip("/")
PASSWORD = (sys.argv[2] if len(sys.argv) > 2 else "") or os.environ.get(
    "SIA_SMOKE_PASSWORD", "admin"
)
OUT = Path(__file__).resolve().parent.parent / "docs" / "screenshots"
CHROMIUM = "/usr/bin/chromium"
OUT.mkdir(parents=True, exist_ok=True)


def shot(page: Page, name: str) -> None:
    page.wait_for_timeout(700)
    page.screenshot(path=str(OUT / f"{name}.png"), full_page=False)
    print(f"  saved {name}.png")


def login(page: Page) -> None:
    page.goto(f"{BASE}/login")
    page.wait_for_selector("input[autocomplete=username]")
    page.fill("input[autocomplete=username]", "admin")
    page.fill("input[autocomplete=current-password]", PASSWORD)
    page.keyboard.press("Enter")
    page.wait_for_timeout(2400)
    page.wait_for_selector("text=Dashboard", timeout=20_000)


def continue_to(page: Page, title: str) -> None:
    page.get_by_role("button", name="Continue").click()
    page.wait_for_selector(f"text={title}")


def run() -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROMIUM, args=["--no-sandbox"])
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
        page = ctx.new_page()
        page.set_default_timeout(30_000)

        login(page)

        # --- Type card ---------------------------------------------------------
        page.goto(f"{BASE}/sources/new")
        page.wait_for_selector("text=Step 1 of 5")
        page.locator("main button", has_text="Web API").click()
        shot(page, "42-webapi-wizard-type")

        # --- Connection + auth -------------------------------------------------
        continue_to(page, "Step 2 of 5")
        page.fill("input[placeholder='SaaS user directory']", "Demo SaaS")
        page.fill("input[placeholder='https://api.example.com']", "http://demo-api:8080")
        page.fill("input[placeholder='/api/v1/users']", "/v1/users")
        page.locator("select").nth(0).select_option("bearer")
        page.wait_for_timeout(300)
        token_field = page.locator("label", has_text="Bearer token")
        token_field.locator("xpath=following-sibling::*[1]").locator("input").fill(
            "demo-bearer-token"
        )
        page.wait_for_timeout(300)
        shot(page, "43-webapi-wizard-connection")

        # --- Records & mapping -------------------------------------------------
        continue_to(page, "Step 3 of 5")
        page.fill("input[placeholder='data.items']", "data.items")
        page.get_by_role("button", name="Auto-map common fields").click()
        page.wait_for_timeout(300)
        page.fill("input[placeholder='id']", "id")
        page.evaluate("document.querySelector('main').scrollTo(0, 0)")
        shot(page, "44-webapi-wizard-mapping")

        # --- Correlation, then review with a live preview ----------------------
        continue_to(page, "Step 4 of 5")
        continue_to(page, "Step 5 of 5")
        page.get_by_role("button", name="Test configuration").click()
        page.wait_for_selector("text=HTTP 200", timeout=30_000)
        page.wait_for_timeout(600)
        shot(page, "45-webapi-wizard-preview")

        # --- Create the source -------------------------------------------------
        page.get_by_role("button", name="Create source").click()
        page.wait_for_selector("text=Source detail", timeout=30_000)
        page.wait_for_timeout(1500)
        shot(page, "46-webapi-source-detail-overview")
        page.get_by_role("tab", name="Accounts").click()
        page.wait_for_timeout(900)
        shot(page, "47-webapi-source-accounts")
        page.get_by_role("tab", name="Entitlements").click()
        page.wait_for_timeout(900)
        shot(page, "48-webapi-source-entitlements")

        browser.close()
    print("done")


if __name__ == "__main__":
    run()
