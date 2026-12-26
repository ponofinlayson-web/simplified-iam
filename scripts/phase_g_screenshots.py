#!/usr/bin/env python3
"""Phase G UI walkthrough + screenshots (70–77) with Playwright + system Chromium.

Configures email against Mailpit through the modal (the real user path), captures every
surface the brief names, and asserts rendered text rather than only the absence of console
errors. The modal body scrolls, so every shot first scrolls its subject into view:

    70-email-card               Settings → the whole Email card: status, from, preset,
                                Configure and Delivery log
    71-email-modal-presets      right after choosing a provider: name, vendor note and
                                documentation link (a native <select> cannot be captured
                                open, so the chosen provider is shown instead)
    72-email-modal-m365         the modal filled with the Microsoft 365 preset
    73-email-modal-advanced     Advanced section scrolled to its top: TLS verification,
                                CA, HELO, timeout, envelope-from, headers, dev sink
    74-email-modal-oauth        OAuth2 client-credentials fields
    75-email-test-connection    per-step connection test results (DNS / Connect /
                                Authenticate / Close), not the "saved" toast
    76-email-delivery-log       the delivery log with a detail drawer (no toast)
    77-email-campaign-mail      the rendered campaign_launched mail, button fully visible

Prerequisites: a running instance (default http://localhost:8095) with the ``mailpit``
overlay up and the admin password still ``admin`` (this script never rotates it).

    uv venv /tmp/pw && uv pip install --python /tmp/pw/bin/python playwright
    /tmp/pw/bin/python scripts/phase_g_screenshots.py [base_url]

Exits non-zero if any console error, failed API response or missing rendered text.
"""

from __future__ import annotations

import http.cookiejar
import json
import sys
import urllib.error
import urllib.request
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
    """Point the app at Mailpit and leave one campaign-launch mail in the outbox."""
    status, _ = api("POST", "/api/auth/login", {"username": "admin", "password": ADMIN_PASSWORD})
    assert status == 200, "admin/admin login failed during seed (this script never rotates it)"

    status, presets = api("GET", "/api/email/presets")
    assert status == 200 and len(presets) >= 10, f"presets missing: {status}"

    status, current = api("GET", "/api/email/settings")
    if not (status == 200 and current.get("enabled") and current.get("source") == "db"):
        status, _ = api(
            "PUT",
            "/api/email/settings",
            {
                "enabled": True,
                "preset": "local_dev",
                "host": "mailpit",
                "port": 1025,
                "security": "none",
                "auth": "none",
                "from_email": "simplified-iam@localhost",
                "from_name": "Simplified-IAM",
            },
        )
        assert status == 200, f"saving Mailpit settings failed: {_}"
        api("POST", "/api/email/test-connection", {})

    # One campaign-launch mail so the delivery log and the rendered-template shot have data.
    status, identities = api("GET", "/api/identities?limit=100")
    rows = (identities or {}).get("items", []) if isinstance(identities, dict) else []
    reviewer = next(
        (row for row in rows if isinstance(row.get("email"), str) and "@" in row["email"]), None
    )
    if reviewer is not None:
        status, campaign = api(
            "POST",
            "/api/campaigns",
            {
                "name": "Phase G email walkthrough",
                "reviewer_identity_id": reviewer["id"],
            },
        )
        if status in (200, 201):
            api("POST", f"/api/campaigns/{campaign['id']}/generate")
            api("POST", f"/api/campaigns/{campaign['id']}/start")
            api("POST", "/api/email/pump")
            api("POST", f"/api/campaigns/{campaign['id']}/cancel")
    api("POST", "/api/email/pump")
    status, messages = api("GET", "/api/email/messages?limit=50")
    return {"messages": (messages or {}).get("items", []), "reviewer": reviewer}


def shot(page: Page, name: str) -> None:
    page.wait_for_timeout(600)
    page.screenshot(path=str(OUT / f"{name}.png"), full_page=False)
    print(f"  saved {name}.png")


# Scrolls an element (or its enclosing card / advanced panel) to the top or centre of its
# nearest scrollable ancestor — the modal body and the page <main> both scroll; neither is
# the window.
_SCROLL_INTO_VIEW = """
([selector, scope, align]) => {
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
  // "center" centres a card that is shorter than the scroller; a taller one aligns to the
  // top like "top" (a negative offset would push it out of view above).
  const offset = align === 'center' ? Math.max(8, (body.clientHeight - el.offsetHeight) / 2) : 8;
  body.scrollTop += er.top - br.top - offset;
  const rr = el.getBoundingClientRect(), bb = body.getBoundingClientRect();
  return {top: Math.round(rr.top), bottom: Math.round(rr.bottom),
          viewTop: Math.round(bb.top), viewBottom: Math.round(bb.bottom),
          fits: rr.top >= bb.top - 1 && rr.bottom <= bb.bottom + 1};
}
"""


def scroll_into_view(page: Page, selector: str, *, align: str = "top", scope: str = "self"):
    """Scroll an element (or its card / advanced panel) into the visible part of its scroller."""
    result = page.evaluate(_SCROLL_INTO_VIEW, [selector, scope, align])
    page.wait_for_timeout(350)
    return result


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


def assert_visible(page: Page, selector: str, label: str, *, card: bool = False) -> None:
    """Fail unless the element sits wholly inside its scroller's visible box."""
    box = visible_box(page, selector, card=card)
    assert box and box["fits"], f"{label} not fully visible for its screenshot: {box}"
    print(
        f"  asserted {label} fully in view: y={box['top']}..{box['bottom']}"
        f" (scroller {box['viewTop']}..{box['viewBottom']})"
    )


def wait_no_toast(page: Page) -> None:
    """Toasts live bottom-right for 4.5 s and overlap a drawer footer; never shoot one."""
    page.wait_for_function(
        "() => ![...document.querySelectorAll('[role=status]')].some(t => t.offsetParent !== null)",
        timeout=10_000,
    )


def assert_preview_shows_button(page: Page, button: str = "Open the delivery log") -> dict:
    """The preview iframe must show its mail's button whole, inside the open drawer."""
    page.wait_for_function(
        """() => {
          const f = document.querySelector('[data-testid=email-html-preview]');
          const doc = f && f.contentDocument;
          return !!doc && doc.readyState === 'complete' && f.getBoundingClientRect().height > 0;
        }""",
        timeout=10_000,
    )
    page.wait_for_timeout(300)
    box = page.evaluate(
        """([button]) => {
          const f = document.querySelector('[data-testid=email-html-preview]');
          const doc = f.contentDocument;
          const a = [...doc.querySelectorAll('a')].find(x => x.textContent.trim() === button);
          const fr = f.getBoundingClientRect(), ar = a.getBoundingClientRect();
          let d = f; while (d && !(d.scrollHeight > d.clientHeight + 10
                 && /(auto|scroll)/.test(getComputedStyle(d).overflowY))) d = d.parentElement;
          const dr = d ? d.getBoundingClientRect() : {top: 0, bottom: innerHeight};
          return {frameHeight: Math.round(fr.height), docHeight: doc.documentElement.scrollHeight,
                  button: a.textContent.trim(), buttonBottom: Math.round(ar.bottom),
                  frameBottom: Math.round(fr.bottom), drawerBottom: Math.round(dr.bottom),
                  buttonInsideFrame: ar.bottom <= fr.height && ar.top >= 0,
                  frameInsideDrawer: fr.top >= dr.top && fr.bottom <= dr.bottom};
        }""",
        [button],
    )
    assert box["buttonInsideFrame"], f"the mail's button is clipped by the preview: {box}"
    assert box["frameInsideDrawer"], f"HTML preview runs past the drawer: {box}"
    print(
        f"  asserted preview shows '{box['button']}' whole: frame {box['frameHeight']}px"
        f" (document {box['docHeight']}px), button bottom {box['buttonBottom']}px,"
        f" frame bottom {box['frameBottom']} <= drawer {box['drawerBottom']}"
    )
    return box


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
    print(f"seeded {len(seeded['messages'])} outbox message(s)")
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

        # --- 70. Email card, whole card in view -------------------------------------------
        page.goto(f"{BASE}/settings")
        page.wait_for_selector("[data-testid=email-status]")
        status_text = page.locator("[data-testid=email-status]").first.inner_text()
        assert "Not configured" not in status_text, f"email not configured: '{status_text}'"
        print(f"  asserted email card status: '{status_text}'")
        expect_text(page, "simplified-iam@localhost", "from address on the card")
        scroll_into_view(page, "[data-testid=email-status]", align="center", scope="card")
        assert_visible(page, "[data-testid=email-status]", "Email card", card=True)
        shot(page, "70-email-card")

        # --- 71. Provider chosen: name, vendor note, documentation link -------------------
        page.get_by_test_id("email-configure").click()
        page.wait_for_selector("[data-testid=email-preset]")
        page.get_by_test_id("email-preset").select_option(label="Microsoft 365 / Exchange Online")
        expect_text(page, "SMTP AUTH must be enabled for the mailbox", "preset vendor note")
        expect_text(page, "Vendor documentation", "preset doc link")
        scroll_into_view(page, "[data-testid=email-preset]")
        assert_visible(page, "[data-testid=email-preset]", "provider select")
        shot(page, "71-email-modal-presets")

        # --- 72. M365 pre-fill --------------------------------------------------------------
        host = page.get_by_test_id("email-host").input_value()
        assert host == "smtp.office365.com", f"M365 host not pre-filled: '{host}'"
        port = page.get_by_test_id("email-port").input_value()
        assert port == "587", f"M365 port not pre-filled: '{port}'"
        print(f"  asserted M365 pre-fill: {host}:{port}")
        page.get_by_test_id("email-from").fill("simplified-iam@localhost")
        scroll_into_view(page, "[data-testid=email-host]")
        assert_visible(page, "[data-testid=email-from]", "sender fields")
        shot(page, "72-email-modal-m365")

        # --- 73. Advanced: TLS / CA / HELO / timeout / headers / dev sink -----------------
        page.get_by_test_id("email-advanced-toggle").click()
        page.wait_for_selector("[data-testid=email-ca-pem]")
        page.get_by_test_id("email-dev-sink").select_option("outbox_only")
        page.wait_for_timeout(300)
        scroll_into_view(page, "[data-testid=email-ca-pem]", align="panel")
        assert_visible(page, "[data-testid=email-ca-pem]", "custom CA field")
        assert_visible(page, "[data-testid=email-dev-sink]", "development sink select")
        expect_text(page, "Verify TLS certificate", "TLS verification toggle")
        expect_text(page, "HELO hostname", "HELO field")
        expect_text(page, "Extra headers", "extra headers")
        shot(page, "73-email-modal-advanced")
        page.get_by_test_id("email-dev-sink").select_option("none")

        # --- 74. OAuth2 fields --------------------------------------------------------------
        page.get_by_test_id("email-auth").select_option("oauth2_client")
        page.wait_for_selector("[data-testid=email-oauth-tenant]")
        expect_text(page, "Tenant ID / domain", "OAuth2 tenant field label")
        page.get_by_test_id("email-oauth-tenant").fill("11111111-2222-3333-4444-555555555555")
        page.get_by_test_id("email-oauth-client-id").fill("client-id-walkthrough")
        page.wait_for_timeout(400)
        scroll_into_view(page, "[data-testid=email-oauth-tenant]")
        assert_visible(page, "[data-testid=email-oauth-token-url]", "OAuth2 client fields")
        shot(page, "74-email-modal-oauth")
        # Back to the Mailpit setup so Save + the test path stay real.
        page.get_by_test_id("email-auth").select_option("none")
        page.get_by_test_id("email-preset").select_option(label="Local development (Mailpit)")
        page.get_by_test_id("email-from").fill("simplified-iam@localhost")

        # --- 75. Test connection: the per-step results, no "saved" toast -------------------
        page.get_by_test_id("email-save").click()
        page.wait_for_timeout(1200)
        wait_no_toast(page)
        page.get_by_test_id("email-configure").click()
        page.wait_for_selector("[data-testid=email-test-connection]")
        page.get_by_test_id("email-test-connection").click()
        page.wait_for_selector("[data-testid=email-test-result]")
        expect_text(page, "Connection test: passed", "test connection verdict")
        result = page.locator("[data-testid=email-test-result]").first.inner_text()
        for step in ("DNS", "Connect", "Authenticate", "Close"):
            assert step in result, f"connection step {step!r} missing from: {result!r}"
        print(f"  asserted connection steps: {result[:160]!r}")
        scroll_into_view(page, "[data-testid=email-test-result]")
        assert_visible(page, "[data-testid=email-test-result]", "connection step results")
        wait_no_toast(page)
        shot(page, "75-email-test-connection")

        # --- 76. Delivery log with a detail drawer, no toast -------------------------------
        # A fresh test message through the UI, so the log's first page holds this run's mail.
        page.get_by_test_id("email-test-recipient").fill("reviewer@example.com")
        page.get_by_test_id("email-send-test").click()
        page.wait_for_selector("[data-testid=email-test-sent]")
        sent_text = page.locator("[data-testid=email-test-sent]").first.inner_text()
        assert "sent" in sent_text, f"test message not delivered: {sent_text!r}"
        print(f"  asserted test message delivered: {sent_text.strip()!r}")
        page.get_by_test_id("email-open-log").click()
        page.wait_for_selector("[data-testid=email-log-table]")
        page.wait_for_selector("table tbody tr")
        expect_text(page, "Simplified-IAM test message", "logged test message subject")
        page.get_by_test_id("email-log-status").select_option("sent")
        page.wait_for_timeout(500)
        page.get_by_role("button", name="View").first.click()
        page.wait_for_selector("[data-testid=email-html-preview]")
        scroll_into_view(page, "[data-testid=email-html-preview]")
        assert_preview_shows_button(page)
        wait_no_toast(page)
        shot(page, "76-email-delivery-log")

        # --- 77. Rendered campaign mail, button fully visible ------------------------------
        page.goto(f"{BASE}/email/log")
        page.wait_for_selector("[data-testid=email-log-table]")
        page.wait_for_selector("table tbody tr")
        page.get_by_test_id("email-log-template").select_option("campaign_launched")
        page.get_by_test_id("email-log-status").select_option("sent")
        page.wait_for_timeout(600)
        page.get_by_role("button", name="View").first.click()
        page.wait_for_selector("[data-testid=email-html-preview]")
        scroll_into_view(page, "[data-testid=email-html-preview]")
        assert_preview_shows_button(page, button="Open my review queue")
        wait_no_toast(page)
        shot(page, "77-email-campaign-mail")

        for path in ("/settings", "/email/log", "/campaigns"):
            page.goto(f"{BASE}{path}")
            page.wait_for_timeout(700)

        browser.close()

    failures = console_errors + api_failures
    if failures:
        print("\nFAIL — browser/API errors:")
        for failure in failures:
            print(f"  {failure}")
        sys.exit(1)
    print(f"\nPhase G screenshots done: 8 captured to {OUT}")


if __name__ == "__main__":
    main()
