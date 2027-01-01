#!/usr/bin/env python3
"""Phase F UI walkthrough + screenshots (60–66) with Playwright + system Chromium.

Seeds catalog-linked data through the API, then drives the browser as the bootstrap admin
(``admin``/``admin`` — this script never rotates the admin password), visits every catalog
surface, asserts rendered text (not only the absence of console errors), and captures:

    60-catalog-vendors            /catalog with vendor cards
    60b-catalog-rules             the sensitive-action rule set expanded (include / exclude)
    60c-catalog-admin-panel       Linking & suggestions tab: Reload catalog, Auto-link on sync
    61-catalog-privileged         /catalog filtered to privileged roles
    62-catalog-role-drawer        role detail drawer with the actions section expanded
    63-entitlement-catalog-card   entitlement drawer with the vendor role card
    64-campaign-item-badge        campaign detail showing a privileged · <role> badge
    65-access-profile-catalog     access profile drawer with "Privileged via catalog"
    65b-access-profiles-list      the access profiles list page (no drawer): badges per row
    66-dashboard-privileged-kpi   dashboard privileged KPI + "Privileged by vendor" card

Prerequisites: a running instance (default http://localhost:8095) whose admin password is
``admin``. A Microsoft Entra ID source is optional: when it exists its directory-role
entitlements are used, otherwise an existing entitlement is linked to a privileged catalog role.

    uv venv /tmp/pw && uv pip install --python /tmp/pw/bin/python playwright
    /tmp/pw/bin/python scripts/phase_f_screenshots.py [base_url]

Exits non-zero if any console error, failed API response or missing rendered text.
"""

from __future__ import annotations

import http.cookiejar
import json
import re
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

    # Prefer a directory-role entitlement from an Entra source (auto-linked on sync).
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
            "no entitlement to link; create an Entra source or sync a source"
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


def wait_for_chart_curves(page: Page, timeout_ms: int = 6000) -> None:
    """Block until every animated recharts curve (Area / Line) spans the plot's width."""
    deadline = time.monotonic() + timeout_ms / 1000
    while True:
        spans = page.evaluate(
            """() => [...document.querySelectorAll('.recharts-area-curve, .recharts-line-curve')]
                 .map((p) => { const b = p.getBBox(); return b ? b.width : 0; })"""
        )
        plot = page.evaluate(
            """() => { const r = document.querySelector('.recharts-surface');
                      return r ? r.getBoundingClientRect().width : 0; }"""
        )
        if spans and plot and all(w >= plot * 0.8 for w in spans):
            print(f"  asserted {len(spans)} chart curve(s) span the plot after the animation")
            return
        assert time.monotonic() < deadline, f"chart curves did not finish drawing: {spans} / {plot}"
        page.wait_for_timeout(150)


def clear_cut_at_drawer_bottom(page: Page) -> None:
    """Scroll the drawer's body until no text line or control is sliced by its bottom edge.

    A drawer's body is a scroller with whole blocks and gaps between them; when a block
    (a card heading, a textarea) straddles the edge, the frame shows a half-cut line. The
    body is scrolled by the straddling leaf's overlap, so the edge falls in a gap.
    """
    page.wait_for_timeout(250)
    for _ in range(6):
        moved = page.evaluate(
            """() => {
              const body = document.querySelector('[role="dialog"] .overflow-y-auto');
              if (!body) return null;
              const bb = body.getBoundingClientRect();
              let worst = 0;
              for (const el of body.querySelectorAll('*')) {
                if (el.children.length && !el.matches('input, select, textarea, button')) continue;
                const r = el.getBoundingClientRect();
                if (r.width === 0 || r.height === 0) continue;
                if (r.top < bb.bottom - 2 && r.bottom > bb.bottom + 2) {
                  worst = Math.max(worst, r.bottom - bb.bottom);
                }
              }
              if (worst > 0) body.scrollTop += worst + 6;
              return worst;
            }"""
        )
        if not moved:
            break
        page.wait_for_timeout(200)
    else:
        raise AssertionError("the drawer body still shows a sliced line after six scroll steps")
    # A section heading left alone at the bottom edge (its rows below the edge) is a weaker
    # frame than the gap before it: push such an orphan out of view.
    for _ in range(4):
        orphan = page.evaluate(
            """() => {
              const body = document.querySelector('[role="dialog"] .overflow-y-auto');
              if (!body) return null;
              const bb = body.getBoundingClientRect();
              for (const el of body.querySelectorAll('h1, h2, h3, h4, [data-testid$="-heading"]')) {
                const r = el.getBoundingClientRect();
                if (r.top < bb.top || r.bottom > bb.bottom) continue;
                const next = el.nextElementSibling;
                const nextTop = next ? next.getBoundingClientRect().top : Infinity;
                if (nextTop >= bb.bottom - 1) {
                  body.scrollTop += r.height + 12;
                  return Math.round(r.height + 12);
                }
              }
              return 0;
            }"""
        )
        if not orphan:
            break
        page.wait_for_timeout(200)


def shot(page: Page, name: str) -> None:
    page.wait_for_timeout(600)
    settle_overlay(page)
    page.screenshot(path=str(OUT / f"{name}.png"), full_page=False, animations="disabled")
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
        # At 900 px the vendor cards start on the frame's last rows (their tops sliced); a taller
        # frame shows the rule set and the first whole row of vendor cards below it.
        page.set_viewport_size({"width": 1440, "height": 1180})
        page.wait_for_timeout(400)
        page.evaluate("document.querySelector('main').scrollTo(0, 0)")
        cards = page.locator('[data-testid^="vendor-card-"]').first
        card_box = cards.bounding_box()
        assert card_box and card_box["y"] + card_box["height"] <= 1180, card_box
        print(
            "  asserted the first vendor card is whole below the rule set"
            f" (bottom {card_box['y'] + card_box['height']:.0f}px)"
        )
        shot(page, "60b-catalog-rules")
        page.set_viewport_size({"width": 1440, "height": 900})
        page.wait_for_timeout(400)
        # The admin tab (administrators only) carries the reload control and the auto-link
        # switch the refresh page describes; the frame must show both, no overlay.
        page.get_by_role("button", name=re.compile(r"Sensitive-action rule")).click()
        page.get_by_role("tab", name="Linking & suggestions").click()
        page.wait_for_selector("text=Reload catalog")
        page.wait_for_selector("text=Auto-link on sync")
        expect_text(page, "Sync the privileged flag", "admin panel second switch")
        shot(page, "60c-catalog-admin-panel")
        page.get_by_role("tab", name="Browse").click()
        page.wait_for_selector("text=Enabled vendors")

        # --- 61. Privileged role in the drawer, with its basis ------------------------------
        # A rule-based role: the drawer's "Why this is privileged" box names the sensitive
        # actions that matched (a vendor-marked role only quotes the vendor's description).
        page.get_by_label("Privileged only").check()
        page.wait_for_timeout(900)
        page.wait_for_selector("[data-testid=privileged-badge]")
        expect_text(
            page,
            "Rule: the role can perform one or more sensitive actions.",
            "privileged basis text",
        )
        rule_role = "Application Administrator"
        page.fill("input[aria-label='Search catalog roles']", rule_role)
        page.wait_for_timeout(900)
        row = page.get_by_role("row").filter(has_text=rule_role).first
        expect_text(page, rule_role, "the rule-based privileged role row")
        row.click()
        page.wait_for_selector("text=Why this is privileged")
        drawer = page.locator('[role="dialog"]')
        badge = drawer.locator("[data-testid=privileged-badge]").first.inner_text()
        assert "Rule" in badge, f"the drawer badge does not name the rule basis: {badge!r}"
        detail = drawer.locator("text=Why this is privileged").locator("..").inner_text()
        assert "microsoft.directory/" in detail, detail
        matched = next(
            (line for line in detail.splitlines() if "microsoft.directory/" in line), detail
        )
        print(f"  asserted drawer basis {badge.strip()!r}: {matched[:90]}")
        page.evaluate("() => document.querySelector('main').scrollTo(0, 0)")
        page.wait_for_timeout(400)
        clear_cut_at_drawer_bottom(page)
        shot(page, "61-catalog-privileged")
        page.keyboard.press("Escape")
        page.wait_for_selector('[role="dialog"]', state="detached")
        page.wait_for_timeout(400)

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

        # --- 65b. Access profiles list (no drawer) ------------------------------------------
        page.goto(f"{BASE}/access-profiles")
        page.wait_for_selector("text=Privileged vendor roles")
        row = page.locator("tbody tr", has_text="Privileged vendor roles")
        assert row.count() == 1, f"the seeded access profile row is listed {row.count()} times"
        row_text = row.first.inner_text()
        for expected in ("Active", "Default route"):
            assert expected in row_text, f"'{expected}' is not in the list row: {row_text!r}"
        assert page.locator('[role="dialog"]').count() == 0, "a drawer is open on the list page"
        page.wait_for_timeout(400)
        shot(page, "65b-access-profiles-list")

        # --- 65. Access profile privileged summary (the drawer) ----------------------------
        page.click("text=Privileged vendor roles")
        page.wait_for_selector("text=Privileged via catalog")
        expect_text(page, "Privileged via catalog · 1 role", "profile privileged summary")
        shot(page, "65-access-profile-catalog")
        page.keyboard.press("Escape")
        page.wait_for_selector('[role="dialog"]', state="detached")

        # --- 66. Dashboard privileged KPI ---------------------------------------------------
        page.goto(f"{BASE}/")
        page.wait_for_selector("text=Privileged by vendor")
        expect_text(page, seeded["vendor"], "dashboard vendor breakdown")
        kpi = page.locator("text=/\\d+ privileged/").first.inner_text()
        print(f"  asserted dashboard KPI hint: '{kpi}'")
        # Recharts draws the sync-activity areas with an entrance animation: a frame taken
        # while it runs shows the axes and no line. Wait for the curves to span the plot.
        wait_for_chart_curves(page)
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
