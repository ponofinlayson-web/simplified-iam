#!/usr/bin/env python3
"""Phase E UI walkthrough + screenshots with Playwright + system Chromium.

Seeds a tiny governance dataset through the API (file source, reviewer, campaign with
one revoked + the rest approved items, access profile with a holder), then drives the
browser: logs in as admin, visits every page, records console errors and failed API calls,
and captures the screenshots the Phase E brief asks for (light + dark dashboard).

Prerequisites: a running instance (default http://localhost:8095) whose admin password is
`admin` (fresh dev volume) or already rotated to `Admin-Pass-2026!` by an earlier script.

    uv venv /tmp/pw && uv pip install --python /tmp/pw/bin/python playwright
    /tmp/pw/bin/python scripts/phase_e_screenshots.py [base_url]

Exits non-zero if any console error, page error or failed API response was observed.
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
SAMPLE = Path(__file__).resolve().parent.parent / "sample-data" / "employees.csv"
NEW_PASSWORD = "Admin-Pass-2026!"
REVIEWER_PASSWORD = "Reviewer-Pass-2026!"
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
        return exc.code, exc.read().decode()


def multipart(field: str, filename: str, content: bytes) -> tuple[bytes, str]:
    boundary = "----sia-phase-e"
    body = (
        (
            f"--{boundary}\r\nContent-Disposition: form-data; name={field}; filename={filename}\r\n"
            f"Content-Type: text/csv\r\n\r\n"
        ).encode()
        + content
        + f"\r\n--{boundary}--\r\n".encode()
    )
    return body, f"multipart/form-data; boundary={boundary}"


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


def rotate_if_forced(page: Page, current: str, new: str) -> None:
    """Complete the forced password change a fresh dev boot triggers."""
    if "/change-password" not in page.url:
        return
    page.fill("input[type=password] >> nth=0", current)
    page.fill("input[type=password] >> nth=1", new)
    page.fill("input[type=password] >> nth=2", new)
    page.keyboard.press("Enter")
    page.wait_for_timeout(2200)


def admin_login(page: Page) -> str:
    """Log in as the bootstrap admin; returns the password that actually works.

    A fresh dev boot only forces a change when SIA_BOOTSTRAP_ADMIN_PASSWORD is unset. The demo
    overlays default it to ``admin``, so ``admin`` usually keeps working and nothing rotates;
    the returned value must reflect that, or every later re-login fails with 401.
    """
    page.goto(f"{BASE}/login")
    page.wait_for_selector("input[autocomplete=username]")
    for password in ("admin", NEW_PASSWORD):
        login(page, "admin", password)
        if "/login" in page.url:
            continue  # rejected: try the rotated password
        if "/change-password" not in page.url:
            return password
        rotate_if_forced(page, password, NEW_PASSWORD)
        if "/change-password" in page.url:
            continue  # the rotation did not take
        if "/login" in page.url:
            login(page, "admin", NEW_PASSWORD)
        if "/login" not in page.url:
            return NEW_PASSWORD
    raise SystemExit("could not log in as admin with 'admin' or the rotated password")


def seed() -> dict:
    """Create source + identities, a reviewer, a nearly-complete campaign and a profile."""
    status, _ = api("POST", "/api/auth/login", {"username": "admin", "password": "admin"})
    if status != 200:
        status, _ = api("POST", "/api/auth/login", {"username": "admin", "password": NEW_PASSWORD})
    assert status == 200, "admin login failed during seed"

    config = {
        "delimiter": ",",
        "has_header": True,
        "encoding": "utf-8",
        "mapping": {
            "native_id": "id",
            "account_name": "email",
            "display_name": "name",
            "email": "email",
            "manager": "manager",
            "department": "department",
            "title": "title",
            "location": "location",
            "entitlements": ["groups"],
        },
    }
    status, sources = api("GET", "/api/sources")
    existing = next((s for s in sources["items"] if s["name"].startswith("Phase E HR")), None)
    if existing:
        source = existing
    else:
        status, source = api(
            "POST",
            "/api/sources",
            {
                "name": "Phase E HR feed",
                "description": "Seeded by scripts/phase_e_screenshots.py",
                "source_type": "delimited_file",
                "is_authoritative": True,
                "connector_config": config,
                "correlation_config": [
                    {
                        "account_attr": "email",
                        "identity_attr": "email",
                        "ignore_case": True,
                    }
                ],
                "sync_interval_minutes": None,
                "delete_guard_percent": 10,
            },
        )
        assert status == 201, f"source create failed: {source}"
    body, ctype = multipart("file", SAMPLE.name, SAMPLE.read_bytes())
    req = urllib.request.Request(
        f"{BASE}/api/sources/{source['id']}/upload",
        data=body,
        method="POST",
        headers={"Content-Type": ctype, "Accept": "application/json"},
    )
    with opener.open(req, timeout=60) as resp:
        json.loads(resp.read().decode())

    status, identities = api("GET", "/api/identities?limit=200")
    reviewer_identity = identities["items"][1]
    status, reviewer = api(
        "POST",
        "/api/users",
        {
            "username": "reviewer-e",
            "password": REVIEWER_PASSWORD,
            "role": "reviewer",
            "must_change_password": False,
            "identity_id": reviewer_identity["id"],
        },
    )
    reviewer_id = reviewer["id"] if status == 201 else None
    if reviewer_id is None:
        status, users = api("GET", "/api/users")
        reviewer_id = next(u["id"] for u in users if u["username"] == "reviewer-e")

    status, campaigns = api("GET", "/api/campaigns?limit=50")
    existing = next((c for c in campaigns["items"] if c["name"] == "Q1 access certification"), None)
    if existing:
        campaign = existing
    else:
        status, campaign = api(
            "POST",
            "/api/campaigns",
            {
                "name": "Q1 access certification",
                "description": "Quarterly review of all access held from the HR feed.",
                "reviewer_identity_id": reviewer_identity["id"],
                "due_at": (datetime.now(UTC) + timedelta(days=21)).isoformat(),
                "scope": {"all_sources": True},
            },
        )
        assert status == 201, f"campaign create failed: {campaign}"
    if campaign["status"] == "draft":
        api("POST", f"/api/campaigns/{campaign['id']}/generate")
        status, campaign = api("POST", f"/api/campaigns/{campaign['id']}/start")
    if campaign["status"] == "active":
        status, items = api("GET", f"/api/campaigns/{campaign['id']}/items?limit=500")
        pending = [item for item in items["items"] if item["decision"] == "pending"]
        # Leave two pending so the queue is visible; decide the rest as the reviewer.
        api("POST", "/api/auth/logout")
        status, _ = api(
            "POST",
            "/api/auth/login",
            {"username": "reviewer-e", "password": REVIEWER_PASSWORD},
        )
        assert status == 200, "reviewer login failed during seed"
        for item in pending[:-2]:
            decision = "revoked" if item is pending[0] else "approved"
            body = {"decision": decision}
            if decision == "revoked":
                body["comment"] = "Contractor engagement ended; access no longer required."
            api(
                "POST",
                f"/api/campaigns/{campaign['id']}/items/{item['id']}/decide",
                body,
            )
        api("POST", "/api/auth/logout")
        status, _ = api("POST", "/api/auth/login", {"username": "admin", "password": "admin"})
        if status != 200:
            api(
                "POST",
                "/api/auth/login",
                {"username": "admin", "password": NEW_PASSWORD},
            )

    status, ents = api("GET", f"/api/entitlements?source_id={source['id']}&limit=200")
    status, profiles = api("GET", "/api/access-profiles")
    profile = next((p for p in profiles if p["name"] == "Engineering baseline"), None)
    if not profile:
        ids = [e["id"] for e in ents["items"] if e["name"] in ("engineering", "all-staff")][:2]
        status, profile = api(
            "POST",
            "/api/access-profiles",
            {
                "name": "Engineering baseline",
                "description": "Standard engineering access bundle.",
                "source_id": source["id"],
                "entitlement_ids": ids,
                "is_active": True,
            },
        )
        assert status == 201, f"access profile create failed: {profile}"
    status, holders = api("GET", f"/api/access-profiles/{profile['id']}/holders")
    if not holders:
        api(
            "POST",
            f"/api/access-profiles/{profile['id']}/assign",
            {"identity_id": identities["items"][1]["id"]},
        )
    return {"campaign_id": campaign["id"], "profile_id": profile["id"]}


def main() -> None:
    seeded = seed()
    print(f"seeded campaign #{seeded['campaign_id']}, profile #{seeded['profile_id']}")
    console_errors: list[str] = []
    api_failures: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROMIUM, args=["--no-sandbox"])
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
        page = ctx.new_page()
        page.set_default_timeout(25_000)
        # Chromium logs "Failed to load resource" for every non-2xx response; those are
        # already tracked (with URLs) by the response listener below.
        page.on(
            "console",
            lambda msg: (
                console_errors.append(msg.text)
                if msg.type == "error" and "Failed to load resource" not in msg.text
                else None
            ),
        )
        page.on("pageerror", lambda exc: console_errors.append(f"pageerror: {exc}"))
        # /auth/me 401 is the expected unauthenticated boot probe; the first login attempt
        # with the bootstrap password is expected to fail once it has been rotated.
        expected = ("/api/auth/me", "/api/auth/login")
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

        password = admin_login(page)
        page.wait_for_selector("text=Dashboard")
        page.wait_for_timeout(1500)
        # The sync-activity areas animate in; the frame must show the curves, not only the axes.
        wait_for_chart_curves(page)
        shot(page, "50-dashboard-governance")

        pages = [
            ("/identities", "identities"),
            ("/entitlements", "entitlements"),
            ("/access-profiles", "access profiles"),
            ("/audit", "audit log"),
            ("/syncs", "sync runs"),
            ("/uncorrelated", "uncorrelated"),
            ("/campaigns", "campaigns"),
            ("/reviews", "my reviews"),
            ("/users", "users & roles"),
            ("/settings", "settings"),
            ("/profile", "my access"),
        ]
        for path, label in pages:
            page.goto(f"{BASE}{path}")
            page.wait_for_load_state("networkidle")
            print(f"  visited {label}")

        # --- Campaigns list + detail ---------------------------------------------
        page.goto(f"{BASE}/campaigns")
        page.wait_for_selector("text=Q1 access certification")
        shot(page, "51-campaigns-list")

        # 51b. The New campaign modal with its live estimate: pick a source and the
        # "Estimated items" field counts the access held from it. Nothing is created.
        page.set_viewport_size({"width": 1440, "height": 1300})
        page.get_by_role("button", name="New campaign").first.click()
        page.wait_for_selector('[role="dialog"]')
        page.get_by_placeholder("Q1 2026 access review").fill("Shots access review")
        page.get_by_text("Selected sources", exact=True).click()
        first_source = page.locator('[role="dialog"] input[type="checkbox"]').first
        first_source.check()
        # A strict-mode locator: the dialog holds one "N items" line (the estimate), and the
        # regex pins it to that line so a "0 items" hint elsewhere in the dialog cannot match.
        estimate = page.locator('[role="dialog"]').get_by_text(re.compile(r"^\d+ items?$"))
        estimate.wait_for(timeout=20_000)
        count_text = estimate.first.inner_text()
        assert count_text != "0 items", "the estimate counted no access for the first source"
        print(f"  asserted the wizard's live estimate: {count_text}")
        dialog = page.evaluate(
            "() => { const r = document.querySelector('[role=\"dialog\"]').getBoundingClientRect();"
            " return {top: r.top, bottom: r.bottom, vh: window.innerHeight}; }"
        )
        assert dialog["top"] >= 0 and dialog["bottom"] <= dialog["vh"], dialog
        shot(page, "51b-campaign-wizard-estimate")
        page.get_by_role("button", name="Cancel").click()
        page.wait_for_selector('[role="dialog"]', state="detached")
        page.set_viewport_size({"width": 1440, "height": 900})
        page.wait_for_timeout(300)

        page.click("text=Q1 access certification")
        page.wait_for_selector("text=Review queue")
        shot(page, "52-campaign-detail-overview")
        page.get_by_role("tab", name="Review queue").click()
        page.wait_for_timeout(500)
        shot(page, "53-campaign-detail-queue")
        page.get_by_role("button", name="Revoke").first.click()
        page.wait_for_selector("text=Reason (required)")
        shot(page, "54-decision-modal")
        page.keyboard.press("Escape")

        # --- Access profiles drawer ----------------------------------------------
        page.goto(f"{BASE}/access-profiles")
        page.wait_for_selector("text=Engineering baseline")
        page.click("text=Engineering baseline")
        page.wait_for_selector("text=Holders")
        shot(page, "55-access-profile-holders")
        page.keyboard.press("Escape")

        # --- Audit verify banner ---------------------------------------------------
        # The result is a green role="status" banner ("Chain verified · N entries checked") above
        # the log. The page is at its top so the title, the Verify chain button and the whole
        # banner are in the frame; nothing else is cut at the top bar.
        page.goto(f"{BASE}/audit")
        page.get_by_role("button", name="Verify chain").click()
        page.wait_for_selector("text=Chain verified")
        page.wait_for_timeout(500)
        page.evaluate("() => document.querySelector('main').scrollTo(0, 0)")
        page.wait_for_timeout(300)
        banner = page.locator('[role="status"]').filter(has_text="Chain verified").first
        banner_text = banner.inner_text()
        assert "entries checked" in banner_text, banner_text
        gaps = page.evaluate(
            """() => {
              const b = [...document.querySelectorAll('[role=status]')]
                .find(n => n.innerText.includes('Chain verified'));
              const m = document.querySelector('main');
              const rb = b.getBoundingClientRect(), rm = m.getBoundingClientRect();
              return {top: Math.round(rb.top - rm.top), bottom: Math.round(rm.bottom - rb.bottom)};
            }"""
        )
        assert gaps["top"] >= 0 and gaps["bottom"] >= 0, f"the verify banner is cut ({gaps})"
        assert page.get_by_role("heading", name="Audit log").first.is_visible(), "page title hidden"
        verify_button = page.get_by_role("button", name="Verify chain")
        assert verify_button.is_enabled(), "the button still shows its spinner"
        assert verify_button.locator("svg.animate-spin").count() == 0, "spinner still in the frame"
        print(f"  asserted verify banner whole above the log: {banner_text.splitlines()}")
        shot(page, "56-audit-verify-banner")

        # --- My reviews as the reviewer ------------------------------------------
        api("POST", "/api/auth/logout")
        ctx.clear_cookies()
        page.goto(f"{BASE}/login")
        page.wait_for_selector("input[autocomplete=username]")
        login(page, "reviewer-e", REVIEWER_PASSWORD)
        rotate_if_forced(page, REVIEWER_PASSWORD, REVIEWER_PASSWORD)
        page.goto(f"{BASE}/reviews")
        page.wait_for_selector("text=Q1 access certification")
        shot(page, "57-my-reviews")

        # --- Settings + dark dashboard -------------------------------------------
        ctx.clear_cookies()
        page.goto(f"{BASE}/login")
        page.wait_for_selector("input[autocomplete=username]")
        login(page, "admin", password)
        page.goto(f"{BASE}/settings")
        page.wait_for_selector("text=Settings")
        shot(page, "58-settings")
        page.goto(f"{BASE}/")
        page.wait_for_selector("text=Dashboard")
        page.wait_for_timeout(1200)
        page.evaluate("document.documentElement.classList.add('dark')")
        wait_for_chart_curves(page)
        shot(page, "59-dashboard-dark")
        page.evaluate("document.documentElement.classList.remove('dark')")
        browser.close()

    failures = console_errors + api_failures
    if failures:
        print("\nFAIL — console/API errors observed:")
        for item in failures:
            print(f"  {item}")
        raise SystemExit(1)
    print(f"\nUI walkthrough passed: {len(pages)} pages, 0 console errors, 0 failed API calls.")


if __name__ == "__main__":
    main()
