#!/usr/bin/env python3
"""Phase F UI walkthrough + screenshots (60–66) with Playwright + system Chromium.

Seeds catalog-linked data through the API, then drives the browser as the bootstrap admin
(``admin``/``admin`` — this script never rotates the admin password), visits every catalog
surface, asserts rendered text (not only the absence of console errors), and captures:

    60-catalog-vendors            /catalog with vendor cards
    61-catalog-privileged         /catalog filtered to privileged roles
    62-catalog-role-drawer        role detail drawer with the actions section expanded
    63-entitlement-catalog-card   entitlement drawer with the vendor role card
    64-campaign-item-badge        campaign detail showing a privileged · <role> badge
    65-access-profile-catalog     access profile drawer with "Privileged via catalog"
    66-dashboard-privileged-kpi   dashboard privileged KPI + "Privileged by vendor" card

Prerequisites: a running instance (default http://localhost:8095) whose admin password is
``admin``. The mock-entra profile is optional: when its source exists the directory roles
are used, otherwise an existing entitlement is linked to a privileged catalog role.

    uv venv /tmp/pw && uv pip install --python /tmp/pw/bin/python playwright
    /tmp/pw/bin/python scripts/phase_f_screenshots.py [base_url]

Exits non-zero if any console error, failed API response or missing rendered text.
"""

from __future__ import annotations

import http.cookiejar
import json
import re
import sys
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8095").rstrip("/")
OUT = Path(__file__).resolve().parent.parent / "docs" / "screenshots"
CHROMIUM = "/usr/bin/chromium"
ADMIN_PASSWORD = "admin"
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


def seed() -> dict:
    """Ensure one privileged, catalog-linked entitlement is held, in a profile and a campaign."""
    status, _ = api("POST", "/api/auth/login", {"username": "admin", "password": ADMIN_PASSWORD})
    assert status == 200, "admin/admin login failed during seed (this script never rotates it)"

    status, vendors = api("GET", "/api/catalog/vendors")
    assert status == 200 and vendors["total"] >= 4, f"catalog not seeded: {status}"

    # Prefer a directory-role entitlement from the mock Entra tenant (auto-linked on sync).
    status, ents = api("GET", "/api/entitlements?limit=200")
    linked = [e for e in ents["items"] if e.get("catalog") and e.get("is_privileged")]
    if not linked:
        # Fall back: link an unlinked entitlement manually to a privileged shipped role.
        status, roles = api("GET", "/api/catalog/roles?privileged=true&vendor=okta&limit=5")
        role = (
            next(iter(roles["items"]), None)
            or api("GET", "/api/catalog/roles?privileged=true&limit=1")[1]["items"][0]
        )
        target = next((e for e in ents["items"] if not e.get("catalog")), None)
        assert target is not None, (
            "no entitlement to link; run live_entra_smoke.py or sync a source"
        )
        status, _ = api(
            "POST",
            "/api/catalog/links",
            {"entitlement_id": target["id"], "catalog_role_id": role["id"]},
        )
        assert status == 200, f"manual link failed: {status}"
        status, ents = api("GET", "/api/entitlements?limit=200")
        linked = [e for e in ents["items"] if e.get("catalog") and e.get("is_privileged")]
    entitlement = linked[0]

    # Holder identity for the campaign reviewer and the profile assignment.
    status, holders = api("GET", f"/api/entitlements/{entitlement['id']}/holders")
    identities = api("GET", "/api/identities?limit=200")[1]["items"]
    holder_id = (
        next((h.get("identity_id") for h in holders if h.get("identity_id")), None)
        or identities[0]["id"]
    )

    status, profiles = api("GET", "/api/access-profiles")
    profile = next((p for p in profiles if p["name"] == "Privileged vendor roles"), None)
    if not profile:
        status, profile = api(
            "POST",
            "/api/access-profiles",
            {
                "name": "Privileged vendor roles",
                "description": "Catalog-classified privileged roles (Phase F walkthrough).",
                "source_id": entitlement["source_id"],
                "entitlement_ids": [entitlement["id"]],
                "is_active": True,
            },
        )
        assert status == 201, f"access profile create failed: {profile}"
    status, profile_holders = api("GET", f"/api/access-profiles/{profile['id']}/holders")
    if not profile_holders:
        api("POST", f"/api/access-profiles/{profile['id']}/assign", {"identity_id": holder_id})

    reviewer_identity = next((i for i in identities if i["id"] != holder_id), identities[0])
    status, holders = api("GET", f"/api/entitlements/{entitlement['id']}/holders")
    assert status == 200 and holders, (
        f"entitlement {entitlement['id']} has no holders; "
        f"sync source {entitlement['source_id']} first"
    )
    status, campaigns = api("GET", "/api/campaigns?limit=50")
    campaign = next(
        (c for c in campaigns["items"] if c["name"] == "Privileged access certification"), None
    )
    if not campaign:
        status, campaign = api(
            "POST",
            "/api/campaigns",
            {
                "name": "Privileged access certification",
                "description": "Certify catalog-classified privileged access (Phase F).",
                "reviewer_identity_id": reviewer_identity["id"],
                "due_at": (datetime.now(UTC) + timedelta(days=14)).isoformat(),
                "scope": {"all_sources": True},
            },
        )
        assert status == 201, f"campaign create failed: {campaign}"
    if campaign["status"] == "draft":
        api("POST", f"/api/campaigns/{campaign['id']}/generate")
        status, campaign = api("POST", f"/api/campaigns/{campaign['id']}/start")
    elif campaign["status"] == "active":
        # Regenerating is idempotent (decided rows are kept); it restores items for access that
        # appeared after the campaign started, e.g. a directory role re-synced above.
        status, items = api("GET", f"/api/campaigns/{campaign['id']}/items?limit=500")
        held = [
            i
            for i in (items or {}).get("items", [])
            if i["entitlement_id"] == entitlement["id"] and i.get("catalog")
        ]
        if not held:
            api("POST", f"/api/campaigns/{campaign['id']}/generate")
    return {
        "campaign_id": campaign["id"],
        "profile_id": profile["id"],
        "entitlement_id": entitlement["id"],
        "role_name": entitlement["catalog"]["role_name"],
        "vendor": entitlement["catalog"].get("vendor") or entitlement["catalog"]["vendor_code"],
    }


def shot(page: Page, name: str) -> None:
    page.wait_for_timeout(600)
    page.screenshot(path=str(OUT / f"{name}.png"), full_page=False)
    print(f"  saved {name}.png")


def login(page: Page, username: str, password: str) -> None:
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


def expect_text(page: Page, text: str, label: str) -> None:
    page.wait_for_selector(f"text={text}", timeout=20_000)
    print(f"  asserted {label}: '{text}'")


def main() -> None:
    seeded = seed()
    print(
        f"seeded campaign #{seeded['campaign_id']}, profile #{seeded['profile_id']}, "
        f"entitlement #{seeded['entitlement_id']} → {seeded['vendor']} / {seeded['role_name']}"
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
        expected = ("/api/auth/me",)
        page.on(
            "response",
            lambda resp: (
                api_failures.append(f"{resp.status} {resp.url}")
                if resp.status >= 400
                and "/api/" in resp.url
                and not any(resp.url.split("?")[0].endswith(path) for path in expected)
                else None
            ),
        )

        login(page, "admin", ADMIN_PASSWORD)
        page.wait_for_selector("text=Dashboard")

        # --- 60. Catalog vendors -------------------------------------------------------------
        page.click("text=Role Catalog")
        page.wait_for_selector("text=Role Catalog")
        page.wait_for_selector("text=Microsoft")
        expect_text(page, "privileged", "vendor card privileged count")
        shot(page, "60-catalog-vendors")
        # The rule set is visible so an auditor can disagree with a specific pattern.
        page.get_by_role("button", name=re.compile(r"Sensitive-action rule")).click()
        page.wait_for_selector("text=Include patterns")
        expect_text(page, "microsoft.directory/users/password/*", "visible include pattern")
        shot(page, "60b-catalog-rules")

        # --- 61. Privileged filter -----------------------------------------------------------
        page.get_by_label("Privileged only").check()
        page.wait_for_timeout(900)
        page.wait_for_selector("[data-testid=privileged-badge]")
        expect_text(
            page,
            "Rule: the role can perform one or more sensitive actions.",
            "privileged basis text",
        )
        shot(page, "61-catalog-privileged")

        # --- 62. Role drawer with actions ----------------------------------------------------
        page.get_by_label("Privileged only").uncheck()
        page.wait_for_timeout(600)
        page.fill("input[aria-label='Search catalog roles']", seeded["role_name"])
        page.wait_for_timeout(900)
        page.get_by_role("row").filter(has_text=seeded["role_name"]).first.click()
        page.wait_for_selector("text=Vendor description")
        expect_text(page, seeded["role_name"], "drawer role name")
        page.get_by_role("button", name="Sensitive actions").click()
        page.wait_for_selector("text=Why this is privileged")
        shot(page, "62-catalog-role-drawer")
        page.keyboard.press("Escape")

        # --- 63. Entitlement detail catalog card ---------------------------------------------
        page.goto(f"{BASE}/entitlements")
        page.wait_for_selector("text=Vendor role")
        page.get_by_label("Search entitlements").fill(seeded["role_name"])
        page.wait_for_timeout(900)
        page.get_by_role("row").filter(has_text=seeded["role_name"]).first.click()
        page.wait_for_selector("text=Vendor role")
        expect_text(page, "View in catalog", "entitlement catalog card link")
        expect_text(page, seeded["role_name"], "entitlement catalog role name")
        shot(page, "63-entitlement-catalog-card")
        page.keyboard.press("Escape")

        # --- 64. Campaign item badge ---------------------------------------------------------
        page.goto(f"{BASE}/campaigns")
        page.wait_for_selector("text=Privileged access certification")
        page.click("text=Privileged access certification")
        page.get_by_role("tab", name="Items").click()
        page.wait_for_selector("table tbody tr")
        badge_locator = page.locator("[data-testid=item-privileged-badge]").filter(
            has_text=seeded["role_name"]
        )
        for _ in range(12):
            if badge_locator.count() > 0:
                break
            next_button = page.get_by_role("button", name="Next page")
            if next_button.is_disabled():
                break
            next_button.click()
            page.wait_for_timeout(350)
        assert badge_locator.count() > 0, "no privileged · <catalog role> badge on any items page"
        badge_locator.first.scroll_into_view_if_needed()
        page.wait_for_timeout(400)
        badge = badge_locator.first.inner_text()
        assert seeded["role_name"] in badge, f"badge '{badge}' does not name the catalog role"
        print(f"  asserted campaign badge text: '{badge}'")
        shot(page, "64-campaign-item-badge")

        # --- 65. Access profile privileged summary ------------------------------------------
        page.goto(f"{BASE}/access-profiles")
        page.wait_for_selector("text=Privileged vendor roles")
        page.click("text=Privileged vendor roles")
        page.wait_for_selector("text=Privileged via catalog")
        expect_text(page, "Privileged via catalog · 1 role", "profile privileged summary")
        shot(page, "65-access-profile-catalog")
        page.keyboard.press("Escape")

        # --- 66. Dashboard privileged KPI ---------------------------------------------------
        page.goto(f"{BASE}/")
        page.wait_for_selector("text=Privileged by vendor")
        expect_text(page, seeded["vendor"], "dashboard vendor breakdown")
        kpi = page.locator("text=/\\d+ privileged/").first.inner_text()
        print(f"  asserted dashboard KPI hint: '{kpi}'")
        shot(page, "66-dashboard-privileged-kpi")

        # Every page still loads cleanly with the catalog in the navigation.
        for path in (
            "/identities",
            "/sources",
            "/audit",
            "/syncs",
            "/uncorrelated",
            "/reviews",
            "/users",
            "/settings",
        ):
            page.goto(f"{BASE}{path}")
            page.wait_for_load_state("networkidle")
        page.get_by_role("link", name="Role Catalog").click()
        page.wait_for_selector("text=Role Catalog")
        print("  nav link reaches /catalog")
        browser.close()

    failures = console_errors + api_failures
    if failures:
        print("\nFAIL — console/API errors observed:")
        for item in failures:
            print(f"  {item}")
        raise SystemExit(1)
    print(
        "\nPhase F UI walkthrough passed: 0 console errors, 0 failed API calls, all text asserted."
    )


if __name__ == "__main__":
    main()
