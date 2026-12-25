#!/usr/bin/env python3
"""Phase F2 UI walkthrough + screenshots (160–165) with Playwright + system Chromium.

Seeds through the API (enable Datadog, one privileged custom role with two attributes and
one linked entitlement), then captures every surface the brief names and asserts rendered
text and geometry rather than only the absence of console errors. For every enabled vendor
tile (at 1440 and 1280 px, light and dark): the name is whole (``scrollWidth <= clientWidth``)
and starts with the vendor name, the stats line is one line, the actions sit on their own row.
For the role list at both widths: no horizontal overflow and the Linked column inside the
viewport, the first privileged pill one line and <= 360 px, short names on one line.

    160-catalog-vendors                enabled-vendor tiles + "Available vendors" rows
    161-catalog-enable-confirm         "Enable GitLab · GitLab?" with the import wording
    162-catalog-custom-role-modal      "Add custom role to Datadog": privileged on, reason
                                       filled, two attribute rows, tier select
    163-catalog-role-drawer-custom     the drawer of the custom role: Custom role badge,
                                       why-privileged panel, Edit / Delete, 1 linked row
    164-catalog-custom-role-delete    "Delete the custom role …?" showing "1 linked
                                       entitlement loses the link"
    165-catalog-vendors-dark           the catalog header and tiles in dark mode

Prerequisites: a running instance with the admin password still ``admin`` (never rotated here).

    /tmp/pw/bin/python scripts/phase_f2_screenshots.py [base_url]

Exits non-zero if any console error, failed API response or missing rendered text.
"""

from __future__ import annotations

import http.cookiejar
import json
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
VENDOR = "datadog"
ROLE_NAME = "Release Manager"
ROLE_KEY = "release-manager"
UI_ROLE_NAME = "Deployment Approver"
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


CSV_BODY = "id,name,email,groups\n1,Release Owner,release.owner@example.com,DD-Release Owner\n"


def upload(path: str) -> int:
    boundary = "----siaf2shots"
    multipart = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="file"; filename="f2.csv"\r\n'
        "Content-Type: text/csv\r\n\r\n"
        f"{CSV_BODY}\r\n"
        f"--{boundary}--\r\n"
    ).encode()
    req = urllib.request.Request(
        BASE + path,
        data=multipart,
        method="POST",
        headers={
            "Accept": "application/json",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
    )
    with opener.open(req, timeout=60) as resp:
        return resp.status


def seed() -> dict:
    """Enable Datadog and make sure one privileged custom role with one link exists."""
    status, _ = api("POST", "/api/auth/login", {"username": "admin", "password": ADMIN_PASSWORD})
    assert status == 200, "admin/admin login failed during seed (this script never rotates it)"

    status, vendors = api("GET", "/api/catalog/vendors")
    cards = {card["code"]: card for card in (vendors or {}).get("items", [])}
    assert status == 200 and VENDOR in cards, f"vendor list missing {VENDOR}: {status}"
    if not cards[VENDOR]["enabled"]:
        status, _ = api("PATCH", f"/api/catalog/vendors/{VENDOR}", {"enabled": True})
        assert status == 200, f"enabling {VENDOR} failed: {_}"
        status, vendors = api("GET", "/api/catalog/vendors")
        cards = {card["code"]: card for card in (vendors or {}).get("items", [])}

    # One source whose single entitlement is linked to the custom role (so the delete
    # confirmation has a non-zero count to show).
    status, sources = api("GET", "/api/sources?limit=100")
    source = next(
        (s for s in (sources or {}).get("items", []) if s.get("name") == "F2 walkthrough"), None
    )
    if source is None:
        status, source = api(
            "POST",
            "/api/sources",
            {
                "name": "F2 walkthrough",
                "source_type": "delimited_file",
                "is_authoritative": False,
                "connector_config": {
                    "delimiter": ",",
                    "has_header": True,
                    "multi_value_sep": ";",
                    "columns": ["id", "name", "email", "groups"],
                    "mapping": {
                        "native_id": "id",
                        "account_name": "name",
                        "display_name": "name",
                        "email": "email",
                        "entitlements": ["groups"],
                    },
                },
                "correlation_config": [{"account_attr": "email", "identity_attr": "email"}],
            },
        )
        assert status in (200, 201), f"source creation failed: {status} {source}"
        source = source if isinstance(source, dict) else {}
        assert upload(f"/api/sources/{source['id']}/upload") == 202, "upload failed"

    entitlement = None
    # The sync runs in the background after an upload; poll before failing.
    for _ in range(10):
        _, entitlements = api("GET", "/api/entitlements?limit=200&q=DD-Release%20Owner")
        rows = (entitlements or {}).get("items", []) if isinstance(entitlements, dict) else []
        entitlement = next((row for row in rows if row.get("name") == "DD-Release Owner"), None)
        if entitlement is not None:
            break
        time.sleep(1.0)
    assert entitlement is not None, "the walkthrough entitlement was not synced"

    status, roles = api("GET", f"/api/catalog/roles?vendor={VENDOR}&origin=custom&limit=50")
    custom = next((r for r in (roles or {}).get("items", []) if r.get("name") == ROLE_NAME), None)
    if custom is None:
        status, custom = api(
            "POST",
            f"/api/catalog/vendors/{VENDOR}/roles",
            {
                "name": ROLE_NAME,
                "key": ROLE_KEY,
                "description": "Release managers approve and ship a production release.",
                "summary": "Approval and production deployment for one team.",
                "category": "Engineering",
                "tier": "admin",
                "privileged": True,
                "privileged_detail": "Can approve and deploy a production release.",
                "attributes": {"team": "platform", "scope": "group"},
            },
        )
        assert status == 201, f"custom role creation failed: {status} {custom}"
        custom = custom if isinstance(custom, dict) else {}

    # The walkthrough creates this one through the modal (162); a previous run's copy is removed
    # so the create path is exercised every time.
    status, roles = api("GET", f"/api/catalog/roles?vendor={VENDOR}&origin=custom&limit=50")
    stale = next((r for r in (roles or {}).get("items", []) if r.get("name") == UI_ROLE_NAME), None)
    if stale is not None:
        status, _ = api("DELETE", f"/api/catalog/roles/{stale['id']}")
        assert status == 200, f"removing the previous walkthrough role failed: {status}"

    status, link = api(
        "POST",
        "/api/catalog/links",
        {"entitlement_id": entitlement["id"], "catalog_role_id": custom["id"]},
    )
    assert status == 200, f"linking failed: {status} {link}"
    vendor_names = {code: card["vendor"] for code, card in cards.items() if card["enabled"]}
    return {"role": custom, "entitlement": entitlement, "vendors": vendor_names}


def shot(page: Page, name: str) -> None:
    page.wait_for_timeout(600)
    page.screenshot(path=str(OUT / f"{name}.png"), full_page=False)
    print(f"  saved {name}.png")


def visible_box(page: Page, selector: str, *, card: bool = False):
    return page.evaluate(
        """([selector, card]) => {
          const base = document.querySelector(selector);
          if (!base) return null;
          const el = card ? (base.closest('section, article, .card') || base) : base;
          let body = el;
          while (body && !(body.scrollHeight > body.clientHeight + 10
                           && /(auto|scroll)/.test(getComputedStyle(body).overflowY))) {
            body = body.parentElement;
          }
          const er = el.getBoundingClientRect();
          const bb = body ? body.getBoundingClientRect() : {top: 0, bottom: innerHeight};
          return {top: Math.round(er.top), bottom: Math.round(er.bottom),
                  viewTop: Math.round(bb.top), viewBottom: Math.round(bb.bottom),
                  fits: er.top >= bb.top - 1 && er.bottom <= bb.bottom + 1};
        }""",
        [selector, card],
    )


def scroll_into_view(page: Page, selector: str, *, align: str = "top", scope: str = "self"):
    """Scroll an element (or its card / panel) to the top or centre of its nearest scroller."""
    result = page.evaluate(
        """([selector, scope, align]) => {
          const base = document.querySelector(selector);
          if (!base) return null;
          const el = scope === 'card' ? (base.closest('section, article, .card') || base)
                   : scope === 'panel' ? (base.closest('.rounded-lg.border') || base)
                   : base;
          let body = el;
          while (body && !(body.scrollHeight > body.clientHeight + 10
                           && /(auto|scroll)/.test(getComputedStyle(body).overflowY))) {
            body = body.parentElement;
          }
          if (!body) return null;
          const er = el.getBoundingClientRect(), br = body.getBoundingClientRect();
          const offset = align === 'center' ? (el.offsetHeight - body.clientHeight) / 2 : 8;
          body.scrollTop += er.top - br.top - offset;
          const rr = el.getBoundingClientRect(), bb = body.getBoundingClientRect();
          return {top: Math.round(rr.top), bottom: Math.round(rr.bottom),
                  viewTop: Math.round(bb.top), viewBottom: Math.round(bb.bottom),
                  fits: rr.top >= bb.top - 1 && rr.bottom <= bb.bottom + 1};
        }""",
        [selector, scope, align],
    )
    page.wait_for_timeout(350)
    return result


def assert_visible(page: Page, selector: str, label: str, *, card: bool = False) -> None:
    """Fail unless the element sits wholly inside its scroller's visible box."""
    box = visible_box(page, selector, card=card)
    assert box and box["fits"], f"{label} not fully visible for its screenshot: {box}"
    print(
        f"  asserted {label} fully in view: y={box['top']}..{box['bottom']}"
        f" (scroller {box['viewTop']}..{box['viewBottom']})"
    )


def wait_no_toast(page: Page) -> None:
    page.wait_for_function(
        "() => ![...document.querySelectorAll('[role=status]')].some(t => t.offsetParent !== null)",
        timeout=10_000,
    )


def assert_tile_layout(page: Page, width: int, vendors: dict[str, str]) -> None:
    """Every enabled tile: full name untruncated, stats on one line, actions on their own row."""
    tiles = page.evaluate(
        """() => [...document.querySelectorAll('[data-testid^=vendor-card-]')].map((card) => {
          const name = card.querySelector('[data-testid^=vendor-name-]');
          const stats = card.querySelector('[data-testid^=vendor-stats-]');
          const actions = card.querySelector('[data-testid^=vendor-add-role-]')
            || card.querySelector('[data-testid^=vendor-disable-]');
          const lh = (el) => parseFloat(getComputedStyle(el).lineHeight)
            || parseFloat(getComputedStyle(el).fontSize) * 1.5;
          const cr = (el) => el ? el.getBoundingClientRect() : null;
          return {
            code: card.dataset.testid.slice('vendor-card-'.length),
            name: name.textContent.trim(),
            nameScroll: name.scrollWidth, nameClient: name.clientWidth,
            statsHeight: stats.clientHeight, statsLine: lh(stats),
            statsScroll: stats.scrollWidth, statsClient: stats.clientWidth,
            actionsTop: actions ? Math.round(cr(actions).top) : null,
            statsBottom: Math.round(cr(stats).bottom),
            tileWidth: Math.round(cr(card).width),
          };
        })"""
    )
    assert tiles, "no enabled vendor tiles rendered"
    for tile in tiles:
        vendor = vendors[tile["code"]]
        assert tile["name"].startswith(vendor), (
            f"{width}px {tile['code']}: name '{tile['name']}' does not start with '{vendor}'"
        )
        assert tile["nameScroll"] <= tile["nameClient"], (
            f"{width}px {tile['code']}: name truncated"
            f" (scroll {tile['nameScroll']} > client {tile['nameClient']})"
        )
        assert tile["statsHeight"] < 1.6 * tile["statsLine"], (
            f"{width}px {tile['code']}: stats wrapped"
            f" ({tile['statsHeight']}px vs line {tile['statsLine']}px)"
        )
        assert tile["statsScroll"] <= tile["statsClient"], (
            f"{width}px {tile['code']}: stats clipped"
            f" (scroll {tile['statsScroll']} > client {tile['statsClient']})"
        )
        if tile["actionsTop"] is not None:
            assert tile["actionsTop"] >= tile["statsBottom"], (
                f"{width}px {tile['code']}: actions share the stats row"
                f" ({tile['actionsTop']} < {tile['statsBottom']})"
            )
        print(
            f"  tile {tile['code']} @{width}px: '{tile['name']}' untruncated"
            f" (scroll {tile['nameScroll']} <= client {tile['nameClient']}), stats one line"
            f" ({tile['statsHeight']}px < {tile['statsLine'] * 1.6:.1f}px),"
            f" actions on their own row"
            f" (top {tile['actionsTop']} >= stats bottom {tile['statsBottom']}),"
            f" tile {tile['tileWidth']}px"
        )


def assert_role_table(page: Page, width: int) -> None:
    """The role list under the tiles: every column in view, one-line pills and short names."""
    table = page.evaluate(
        """() => {
          const wrapper = document.querySelector('table')?.parentElement;
          const ths = [...document.querySelectorAll('table thead th')];
          const th = (label) => ths.find((el) => el.textContent.trim() === label);
          const lh = (el) => parseFloat(getComputedStyle(el).lineHeight);
          const pill = document.querySelector('table tbody [data-testid=privileged-badge]');
          const parts = (el) =>
            [...el.querySelectorAll('span')].filter((s) => !s.hasAttribute('aria-hidden'));
          const basis = (el) => parts(el)[1];
          const label = (el) => parts(el)[0];
          const nameEls = [
            ...document.querySelectorAll('table tbody tr td:first-child p.font-medium'),
          ];
          const names = nameEls.map((p) => ({
            name: p.textContent.trim(),
            lines: Math.round(p.getBoundingClientRect().height / lh(p)),
          }));
          return {
            scroll: wrapper.scrollWidth,
            client: wrapper.clientWidth,
            viewport: window.innerWidth,
            linkedRight: th('Linked')
              ? Math.round(th('Linked').getBoundingClientRect().right)
              : null,
            pill: pill
              ? {
                  width: Math.round(pill.getBoundingClientRect().width),
                  height: pill.clientHeight,
                  line: lh(pill),
                  scroll: pill.scrollWidth,
                  client: pill.clientWidth,
                  // The basis span is the part that ellipsizes; the pill box itself never scrolls.
                  basisScroll: basis(pill).scrollWidth,
                  basisClient: basis(pill).clientWidth,
                  // The flag label must never truncate - only the basis may.
                  labelScroll: label(pill).scrollWidth,
                  labelClient: label(pill).clientWidth,
                  label: label(pill).textContent.trim(),
                }
              : null,
            names,
          };
        }"""
    )
    assert table["pill"], f"{width}px: no privileged row in the role list"
    assert table["scroll"] <= table["client"], (
        f"{width}px: role table overflows horizontally ({table['scroll']} > {table['client']})"
    )
    assert table["linkedRight"] is not None and table["linkedRight"] <= table["viewport"], (
        f"{width}px: Linked header right edge {table['linkedRight']}"
        f" outside the viewport {table['viewport']}"
    )
    pill = table["pill"]
    assert pill["height"] < 1.6 * pill["line"], (
        f"{width}px: privileged pill wraps ({pill['height']}px vs line {pill['line']}px)"
    )
    assert pill["width"] <= 360, f"{width}px: privileged pill is {pill['width']}px wide (> 360)"
    assert pill["scroll"] <= pill["client"], (
        f"{width}px: privileged pill clipped (scroll {pill['scroll']} > client {pill['client']})"
    )
    assert pill["labelScroll"] <= pill["labelClient"] and pill["label"] == "Privileged", (
        f"{width}px: the flag label itself is truncated: {pill['label']!r}"
        f" (scroll {pill['labelScroll']} > client {pill['labelClient']})"
    )
    short = [n for n in table["names"] if len(n["name"]) <= 22]
    wrapped = [n["name"] for n in short if n["lines"] > 1]
    assert not wrapped, f"{width}px: short role names wrap: {wrapped}"
    print(
        f"  role table @{width}px: no horizontal overflow (scroll {table['scroll']}"
        f" <= client {table['client']}), Linked header right {table['linkedRight']}"
        f" <= viewport {table['viewport']}, first privileged pill {pill['width']}px wide"
        f" and one line ({pill['height']}px < {pill['line'] * 1.6:.1f}px; basis"
        f" {'ellipsized to' if pill['basisScroll'] > pill['basisClient'] else 'fits in'}"
        f" {pill['basisClient']}px of {pill['basisScroll']}px, full text in title; label"
        f" {pill['label']!r} untruncated),"
        f" {len(short)} names of <= 22 chars all on one line"
    )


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
        f"seeded custom role {seeded['role']['id']} ({ROLE_NAME})"
        f" linked to entitlement {seeded['entitlement']['id']}"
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
        expected = ("/api/auth/me",)  # the pre-login session probe answers 401 by design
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

        # --- 160. Enabled tiles + Available vendors --------------------------------------
        page.goto(f"{BASE}/catalog")
        page.wait_for_selector("[data-testid=catalog-vendors]")
        expect_text(page, "Enabled vendors", "the Enabled vendors heading")
        expect_text(page, "Available vendors", "the Available vendors card")
        expect_text(page, "Datadog", "Datadog is enabled and shows as a large tile")
        expect_text(page, "GitLab", "a disabled vendor sits in the compact list")
        page.wait_for_selector("[data-testid=catalog-available-vendors] li")
        header = page.locator("[data-testid=catalog-header-counts]").inner_text()
        assert "roles (enabled)" in header and "privileged" in header, f"header counts: '{header}'"
        print(f"  asserted header counts: '{header}'")
        # The page <main> is the scroller. One image must show both sections, so if they do
        # not fit in 900 px the viewport grows (160 is the "both sections" shot).
        box = visible_box(page, "[data-testid=catalog-available-vendors]", card=True)
        if not (box and box["fits"] and box["top"] >= 64):
            page.set_viewport_size({"width": 1440, "height": 1180})
            page.wait_for_timeout(400)
        scroll_into_view(page, "[data-testid=catalog-vendors]")
        assert_visible(page, "[data-testid=catalog-vendors] h3", "Enabled vendors heading")
        assert_visible(
            page, "[data-testid=catalog-available-vendors]", "Available vendors list", card=True
        )
        # Tile geometry at the two review widths: the name must be whole, the stats one line.
        assert_tile_layout(page, 1440, seeded["vendors"])
        assert_role_table(page, 1440)
        page.set_viewport_size({"width": 1280, "height": 1180})
        page.wait_for_timeout(500)
        scroll_into_view(page, "[data-testid=catalog-vendors]")
        assert_tile_layout(page, 1280, seeded["vendors"])
        assert_role_table(page, 1280)
        page.set_viewport_size({"width": 1440, "height": 1180})
        page.wait_for_timeout(500)
        scroll_into_view(page, "[data-testid=catalog-vendors]")
        assert_visible(
            page, "[data-testid=catalog-available-vendors]", "Available vendors list", card=True
        )
        shot(page, "160-catalog-vendors")

        # --- 161. Enable confirmation ----------------------------------------------------------
        page.set_viewport_size({"width": 1440, "height": 900})
        page.get_by_test_id("vendor-enable-gitlab").click()
        page.wait_for_selector("[data-testid=vendor-toggle-confirm]")
        expect_text(page, "Enable GitLab · Groups and projects?", "the enable confirmation title")
        expect_text(page, "Enabling this imports its", "the import wording")
        expect_text(page, "flagged privileged", "the privileged count in the body")
        expect_text(page, "Enable & import native roles", "the confirm button label")
        assert_visible(
            page, "[data-testid=vendor-toggle-confirm]", "Enable confirmation footer button"
        )
        shot(page, "161-catalog-enable-confirm")
        page.get_by_role("button", name="Cancel").click()
        page.wait_for_timeout(500)

        # --- 162. Custom role modal ------------------------------------------------------------
        page.get_by_test_id(f"vendor-add-role-{VENDOR}").click()
        page.wait_for_selector("[data-testid=custom-role-name]")
        expect_text(page, "Add custom role to Datadog", "the modal title")
        page.get_by_test_id("custom-role-name").fill(UI_ROLE_NAME)
        page.get_by_test_id("custom-role-key").fill("deployment-approver")
        page.get_by_test_id("custom-role-category").fill("Engineering")
        page.get_by_test_id("custom-role-description").fill(
            "Approves and ships a production deployment."
        )
        page.get_by_test_id("custom-role-summary").fill("Approval and deployment for one team.")
        page.get_by_test_id("custom-role-tier").select_option(value="admin")
        page.get_by_role("switch", name="Privileged").click()
        page.get_by_test_id("custom-role-reason").fill("Can approve and deploy to production.")
        page.get_by_label("Attribute 1 key").fill("team")
        page.get_by_label("Attribute 1 value").fill("platform")
        page.get_by_test_id("custom-role-add-attribute").click()
        page.get_by_label("Attribute 2 key").fill("scope")
        page.get_by_label("Attribute 2 value").fill("group")
        page.wait_for_timeout(300)
        # The modal body scrolls: bring the tier select up so the reason and both attribute
        # rows sit in view.
        scroll_into_view(page, "[data-testid=custom-role-tier]", align="top")
        assert_visible(page, "[data-testid=custom-role-tier]", "Tier select")
        assert_visible(page, "[data-testid=custom-role-reason]", "Why privileged textarea")
        assert_visible(page, "[aria-label='Attribute 2 value']", "second attribute row")
        shot(page, "162-catalog-custom-role-modal")
        page.get_by_test_id("custom-role-save").click()
        page.wait_for_selector(f"text={UI_ROLE_NAME}")
        wait_no_toast(page)

        # --- 163. Drawer of a custom role ------------------------------------------------------
        page.get_by_test_id(f"role-origin-custom-{seeded['role']['id']}").first.click()
        page.wait_for_selector("[data-testid=origin-badge]")
        expect_text(page, "Custom role", "the Custom role badge in the drawer")
        expect_text(page, "Why this is privileged", "the why-privileged panel")
        expect_text(page, "You can edit or delete it", "the custom-role meta line")
        expect_text(page, "DD-Release Owner", "the linked entitlement row")
        page.get_by_test_id("custom-role-edit").wait_for(state="visible")
        page.get_by_test_id("custom-role-delete").wait_for(state="visible")
        print("  asserted Edit and Delete are offered on a custom role")
        wait_no_toast(page)
        shot(page, "163-catalog-role-drawer-custom")

        # --- 164. Delete confirmation with the linked count -------------------------------------
        page.get_by_test_id("custom-role-delete").click()
        page.wait_for_selector("[data-testid=custom-role-delete-confirm]")
        expect_text(page, f'Delete the custom role "{ROLE_NAME}"?', "the delete confirmation title")
        count_text = page.locator("[data-testid=custom-role-delete-count]").inner_text()
        assert "1 linked entitlement loses the link" in count_text, (
            f"delete count text: '{count_text}'"
        )
        print(f"  asserted the delete confirmation shows the linked count: '{count_text}'")
        assert_visible(
            page, "[data-testid=custom-role-delete-confirm]", "Delete confirmation button"
        )
        shot(page, "164-catalog-custom-role-delete-confirm")
        page.get_by_role("button", name="Cancel").click()
        page.wait_for_timeout(500)
        page.keyboard.press("Escape")
        page.wait_for_timeout(600)

        # --- 165. Dark mode --------------------------------------------------------------------
        page.get_by_role("button", name="Toggle theme").click()
        page.wait_for_timeout(600)
        assert page.evaluate("document.documentElement.classList.contains('dark')"), (
            "dark mode did not switch on"
        )
        print("  asserted the document is in dark mode")
        page.goto(f"{BASE}/catalog")
        page.wait_for_selector("[data-testid=catalog-vendors]")
        scroll_into_view(page, "[data-testid=catalog-vendors]")
        assert_visible(page, "[data-testid=catalog-vendors] h3", "Enabled vendors heading (dark)")
        assert_tile_layout(page, 1440, seeded["vendors"])
        assert_role_table(page, 1440)
        shot(page, "165-catalog-vendors-dark")
        page.get_by_role("button", name="Toggle theme").click()

        browser.close()

    assert not console_errors, f"console errors: {console_errors}"
    assert not api_failures, f"failed API responses: {api_failures}"
    print("No console errors, no failed API responses.")
    print("Phase F2 screenshots 160–165 captured.")


if __name__ == "__main__":
    main()
