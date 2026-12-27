#!/usr/bin/env python3
"""Phase G UI walkthrough + screenshots (70–77) with Playwright + system Chromium.

Configures email against Mailpit through the modal (the real user path), captures every
surface the brief names, and asserts rendered text rather than only the absence of console
errors. The window never scrolls: the page scrolls inside <main>, the modal body above a
fixed footer, so every shot first scrolls its subject into view and a target taller than the
viewport gets the tall viewport (never a half-cut line):

    70-email-card               Settings → the whole Email card: status, from, preset,
                                Configure and Delivery log
    71-email-modal-presets      right after choosing a provider (tall viewport, whole body):
                                name, vendor note and documentation link (a native <select>
                                cannot be captured open, so the chosen provider is shown)
    72-email-modal-m365         the modal filled with the Microsoft 365 preset
    73-email-modal-advanced     Advanced section from its top edge: TLS verification,
                                CA, HELO, timeout, envelope-from, headers, dev sink
    74-email-modal-oauth        OAuth2 client-credentials fields from the auth select down
    75-email-test-connection    per-step connection test results (DNS / Connect /
                                Authenticate / Close), not the "saved" toast
    76-email-delivery-log       the delivery log page itself: filters, rows, statuses, no
                                overlay
    76b-email-message-drawer    the message drawer (drawer viewport, whole): header fields,
                                HTML preview, text version, redacted context, Resend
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


# The window never scrolls: the page scrolls inside <main> under a 64 px top bar; a modal body is
# max-h-[70vh] above a fixed footer; a drawer body is flex-1. A target taller than 900 px gets the
# tall viewport instead of a half-cut line (the brief's rule).
VIEWPORT = {"width": 1440, "height": 900}
TALL_VIEWPORT = {"width": 1440, "height": 1200}
DRAWER_VIEWPORT = {"width": 1440, "height": 1300}
MAIN = "main"
MODAL_BODY = '[role="dialog"] > div.overflow-y-auto'


def use_viewport(page: Page, viewport: dict) -> None:
    page.set_viewport_size(viewport)
    page.wait_for_timeout(350)


def scroll_scroller_to_top(page: Page, selector: str = MAIN) -> None:
    """Scroll the page scroller (<main>) - or a modal body - and the sidebar nav to the top."""
    page.evaluate(
        """(selector) => {
          for (const el of [document.querySelector(selector),
                            document.querySelector('aside nav')]) {
            if (el) el.scrollTo(0, 0);
          }
        }""",
        selector,
    )
    page.wait_for_timeout(250)


def scroll_modal_to_block(page: Page, selector: str) -> None:
    """Scroll the modal body so the block holding the element starts just below its top edge.

    The body's content is one ``space-y-*`` wrapper whose children are the blocks (fields
    group, advanced toggle + panel, test card). The block's top goes 12 px below the body's
    top edge (below the sticky tab strip when the modal has one): the wrapper's 20 px gap then
    ends 8 px above the edge, so the previous block's bottom border (a 4 px sliver of the From
    inputs with a 20 px offset) stays out of frame.
    """
    page.evaluate(
        """(selector) => {
          const body = document.querySelector('[role="dialog"] > div.overflow-y-auto');
          let block = document.querySelector(selector);
          if (!body || !block) return;
          while (block.parentElement && block.parentElement !== body
                 && block.parentElement.parentElement !== body) {
            block = block.parentElement;
          }
          const sticky = document.querySelector('[role="dialog"] [role="tablist"]');
          const stickyWrapper = sticky && sticky.parentElement;
          const stickyHeight =
            stickyWrapper && getComputedStyle(stickyWrapper).position === 'sticky'
              ? stickyWrapper.getBoundingClientRect().height
              : 0;
          const shift = block.getBoundingClientRect().top - body.getBoundingClientRect().top;
          body.scrollTop += shift - stickyHeight - 12;
        }""",
        selector,
    )
    page.wait_for_timeout(350)


def assert_whole_in(page: Page, selector: str, label: str, inside: str = MODAL_BODY) -> None:
    """The element must sit wholly inside its scroller's visible box (no half-cut line)."""
    page.wait_for_timeout(200)
    box = page.evaluate(
        """([selector, inside]) => {
          const a = document.querySelector(selector), b = document.querySelector(inside);
          if (!a || !b) return null;
          const ra = a.getBoundingClientRect(), rb = b.getBoundingClientRect();
          // A sticky tab strip covers the top of the scroller: the element must start below it.
          const sticky = b.querySelector('[role="tablist"]')?.parentElement;
          const covered = sticky && getComputedStyle(sticky).position === 'sticky'
            && ra.top < sticky.getBoundingClientRect().bottom - 1;
          return {top: Math.round(ra.top - rb.top), bottom: Math.round(rb.bottom - ra.bottom),
                  fits: !covered && ra.top >= rb.top - 1 && ra.bottom <= rb.bottom + 1};
        }""",
        [selector, inside],
    )
    assert box and box["fits"], f"{label}: not wholly inside its scroller ({box})"
    print(
        f"  asserted {label} whole ({box['top']}px below / {box['bottom']}px above"
        " the scroller edges)"
    )


def clear_band_above_block(page: Page, block_selector: str) -> None:
    """Scroll the modal body until nothing of the blocks above ``block_selector`` shows.

    The sticky tab strip's own box can end above the band it visually covers, so the bottom
    of the block that scrolled past (the From inputs, a toggle) peeks out between the strip's
    bottom and the block's top. Any content in that band is pushed out by scrolling the body
    by its overlap; the block then starts at the strip's bottom instead of 12 px below it.
    """
    page.wait_for_timeout(200)
    overlap = page.evaluate(
        """([blockSelector, bodySelector]) => {
          const body = document.querySelector(bodySelector);
          const block = document.querySelector(blockSelector);
          if (!body || !block) return null;
          const sticky = body.querySelector('[role="tablist"]')?.parentElement;
          const stripBottom = sticky ? sticky.getBoundingClientRect().bottom
            : body.getBoundingClientRect().top;
          const blockTop = block.getBoundingClientRect().top;
          if (blockTop <= stripBottom + 1) return 0;
          let worst = 0;
          for (const el of body.querySelectorAll('*')) {
            if (el.contains(block) || block.contains(el)) continue;
            const r = el.getBoundingClientRect();
            if (r.height === 0 || r.width === 0) continue;
            if (r.top >= blockTop - 1 || r.bottom <= stripBottom + 1) continue;
            if (el.closest('[role="tablist"]')) continue;
            worst = Math.max(worst, r.bottom - stripBottom);
          }
          if (worst > 0) body.scrollTop += worst + 4;
          return worst;
        }""",
        [block_selector, MODAL_BODY],
    )
    assert overlap is not None, f"no modal body or no block {block_selector!r}"
    page.wait_for_timeout(250)
    if overlap:
        print(f"  scrolled {overlap:.0f}px more to clear the band above {block_selector}")
    left = page.evaluate(
        """([blockSelector, bodySelector]) => {
          const body = document.querySelector(bodySelector);
          const block = document.querySelector(blockSelector);
          const sticky = body.querySelector('[role="tablist"]')?.parentElement;
          const stripBottom = sticky ? sticky.getBoundingClientRect().bottom
            : body.getBoundingClientRect().top;
          const blockTop = block.getBoundingClientRect().top;
          let slivers = 0;
          for (const el of body.querySelectorAll('*')) {
            if (el.contains(block) || block.contains(el)) continue;
            const r = el.getBoundingClientRect();
            if (r.height === 0 || r.width === 0) continue;
            if (r.top >= blockTop - 1 || r.bottom <= stripBottom + 1) continue;
            if (el.closest('[role="tablist"]')) continue;
            slivers += 1;
          }
          return {slivers, gap: Math.round(blockTop - stripBottom)};
        }""",
        [block_selector, MODAL_BODY],
    )
    assert left["slivers"] == 0, (
        f"{left['slivers']} element(s) still show above {block_selector}: {left}"
    )
    print(
        f"  asserted nothing shows between the tab strip and {block_selector} (gap {left['gap']}px)"
    )


def align_bottom_in_body(page: Page, selector: str, gap: int = 14) -> None:
    """Scroll the modal body so the element's bottom edge sits ``gap`` px above the body's.

    The frame then ends on a whole block: whatever follows stays below the edge instead of
    showing as a half-cut line under the footer.
    """
    page.evaluate(
        """([selector, bodySelector, gap]) => {
          const body = document.querySelector(bodySelector);
          const el = document.querySelector(selector);
          if (!body || !el) return;
          const rb = body.getBoundingClientRect(), re = el.getBoundingClientRect();
          body.scrollTop += re.bottom - (rb.bottom - gap);
        }""",
        [selector, MODAL_BODY, gap],
    )
    page.wait_for_timeout(300)


def assert_nothing_under_sticky_strip(page: Page, first_field: str) -> None:
    """The sticky tab strip covers the modal body from its top edge; no scrolled field shows.

    A sticky box sticks at the scroller's content edge, 20 px (the body's top padding) below
    its top: unless the strip takes that padding into its own box, the bottom of a field that
    scrolled past shows in the band above the strip. Asserted: the strip's box starts at the
    body's top edge, and the first field of the section (``first_field``) starts at or below
    the strip's bottom edge.
    """
    page.wait_for_timeout(200)
    box = page.evaluate(
        """([firstField, bodySelector]) => {
          const body = document.querySelector(bodySelector);
          const sticky = body && body.querySelector('[role="tablist"]')?.parentElement;
          const field = document.querySelector(firstField);
          if (!body || !sticky || !field) return null;
          const rb = body.getBoundingClientRect(), rs = sticky.getBoundingClientRect();
          const rf = field.getBoundingClientRect();
          return {stripTop: Math.round(rs.top - rb.top), fieldTop: Math.round(rf.top - rs.bottom),
                  stripPosition: getComputedStyle(sticky).position, scrollTop: body.scrollTop};
        }""",
        [first_field, MODAL_BODY],
    )
    assert box, f"no sticky tab strip or no field {first_field!r} in the modal"
    assert box["stripPosition"] == "sticky", box
    if box["scrollTop"] <= 0:
        # Nothing has scrolled past the strip: it rests at its natural place in the padding
        # and no field can show above it.
        print(
            f"  asserted the tab strip rests in the body's top padding (unscrolled),"
            f" {first_field} below it"
        )
        assert box["fieldTop"] >= 0, box
        return
    assert box["stripTop"] <= 1, (
        f"the tab strip starts {box['stripTop']}px below the body top: {box}"
    )
    assert box["fieldTop"] >= 0, (
        f"a field starts {-box['fieldTop']}px above the strip's bottom: {box}"
    )
    print(
        f"  asserted the tab strip covers the body from its top edge and {first_field} starts"
        f" {box['fieldTop']}px below it"
    )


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
        # The modal body (776 px) is taller than 70vh at 900: the tall viewport shows it whole,
        # from the provider select down to the test card, with no half-cut line at either edge.
        page.get_by_test_id("email-configure").click()
        page.wait_for_selector("[data-testid=email-preset]")
        use_viewport(page, TALL_VIEWPORT)
        page.get_by_test_id("email-preset").select_option(label="Microsoft 365 / Exchange Online")
        expect_text(page, "SMTP AUTH must be enabled for the mailbox", "preset vendor note")
        expect_text(page, "Vendor documentation", "preset doc link")
        scroll_scroller_to_top(page, MODAL_BODY)
        assert_whole_in(page, "[data-testid=email-preset]", "the provider select")
        assert_whole_in(page, "[data-testid=email-send-test]", "the Send a test email button")
        assert_nothing_under_sticky_strip(page, "[data-testid=email-preset]")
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
        assert_nothing_under_sticky_strip(page, "[data-testid=email-preset]")
        shot(page, "72-email-modal-m365")

        # --- 73. Advanced: TLS / CA / HELO / timeout / headers / dev sink -----------------
        page.get_by_test_id("email-advanced-toggle").click()
        page.wait_for_selector("[data-testid=email-ca-pem]")
        page.get_by_test_id("email-dev-sink").select_option("outbox_only")
        page.wait_for_timeout(300)
        # The advanced panel (653 px) and the test card below it end 871 px under the toggle; the
        # body (70vh) must be at least 852 px for them to fit under the strip (62 px) and at most
        # 933 px for the scroll to still reach the toggle (content 1445 px - 512 px). At 1400 the
        # scroll ends 47 px short and the From / Reply-To block shows half-cut above the toggle.
        use_viewport(page, {"width": 1440, "height": 1280})
        # The disclosure toggle and its panel are sibling blocks: starting at the toggle keeps
        # the "Advanced options" header in the frame and the whole panel + test card fit.
        scroll_modal_to_block(page, "[data-testid=email-advanced-toggle]")
        clear_band_above_block(page, "[data-testid=email-advanced-toggle]")
        advanced_panel = "[data-testid=email-advanced-toggle] + *"
        assert_whole_in(page, advanced_panel, "the whole advanced panel")
        assert_whole_in(page, "[data-testid=email-dev-sink]", "the development sink select")
        assert_whole_in(page, "[data-testid=email-send-test]", "the Send a test email button")
        expect_text(page, "Verify TLS certificate", "TLS verification toggle")
        expect_text(page, "HELO hostname", "HELO field")
        expect_text(page, "Extra headers", "extra headers")
        assert_nothing_under_sticky_strip(page, "[data-testid=email-advanced-toggle]")
        shot(page, "73-email-modal-advanced")
        page.get_by_test_id("email-dev-sink").select_option("none")
        # 73 owns the advanced panel; closing it gives 74 the plain OAuth2 form (body 1040 px).
        page.get_by_test_id("email-advanced-toggle").click()
        page.wait_for_selector("[data-testid=email-ca-pem]", state="detached")
        page.wait_for_timeout(300)

        # --- 74. OAuth2 fields --------------------------------------------------------------
        page.get_by_test_id("email-auth").select_option("oauth2_client")
        page.wait_for_selector("[data-testid=email-oauth-tenant]")
        expect_text(page, "Tenant ID / domain", "OAuth2 tenant field label")
        page.get_by_test_id("email-oauth-tenant").fill("11111111-2222-3333-4444-555555555555")
        page.get_by_test_id("email-oauth-client-id").fill("client-id-walkthrough")
        page.wait_for_timeout(400)
        # With OAuth2 selected the body is 1040 px: at 1500 it fits whole, OAuth fields and test
        # card included, so the body stays at its top (no block to align, nothing cut).
        use_viewport(page, {"width": 1440, "height": 1500})
        scroll_scroller_to_top(page, MODAL_BODY)
        assert_whole_in(page, "[data-testid=email-oauth-tenant]", "the OAuth2 tenant field")
        assert_whole_in(page, "[data-testid=email-oauth-token-url]", "OAuth2 client fields")
        assert_whole_in(page, "[data-testid=email-send-test]", "the Send a test email button")
        assert_nothing_under_sticky_strip(page, "[data-testid=email-preset]")
        shot(page, "74-email-modal-oauth")
        # Back to the Mailpit setup so Save + the test path stay real.
        page.get_by_test_id("email-auth").select_option("none")
        page.get_by_test_id("email-preset").select_option(label="Local development (Mailpit)")
        page.get_by_test_id("email-from").fill("simplified-iam@localhost")
        use_viewport(page, VIEWPORT)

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
        use_viewport(page, TALL_VIEWPORT)
        align_bottom_in_body(page, '[data-testid="email-test-result"]')
        assert_whole_in(page, '[data-testid="email-test-result"]', "connection step results")
        wait_no_toast(page)
        shot(page, "75-email-test-connection")
        use_viewport(page, VIEWPORT)

        # --- 76. Delivery log page, then the message drawer (76b) --------------------------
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
        # The log page itself: filters, rows, statuses, no overlay. The status select leaves
        # <main> scrolled; back to the top so the title and the filter bar are whole.
        scroll_scroller_to_top(page)
        # The page is taller than the viewport (25 rows): the title, the filter bar and the
        # first rows are whole, with no overlay on top of them.
        assert_whole_in(page, "[data-testid=email-log-status]", "the status filter", inside=MAIN)
        assert_whole_in(page, "table thead", "the table header", inside=MAIN)
        assert_whole_in(page, "table tbody tr:first-child", "the first log row", inside=MAIN)
        assert page.locator('[role="dialog"]').count() == 0, "76 must show the log page, no overlay"
        # The "Test message queued" toast of the step above lives 4.5 s and would cover the
        # Sent-at cells of the last rows: wait for it to leave before the capture.
        wait_no_toast(page)
        shot(page, "76-email-delivery-log")
        # The drawer's content (header fields, HTML preview, text version, redacted context,
        # Resend) is 1085 px: the drawer viewport shows all of it, the context included.
        page.get_by_role("button", name="View").first.click()
        page.wait_for_selector("[data-testid=email-html-preview]")
        use_viewport(page, DRAWER_VIEWPORT)
        scroll_scroller_to_top(page, '[role="dialog"] .overflow-y-auto')
        assert_preview_shows_button(page)
        assert_whole_in(
            page, '[role="dialog"] .overflow-y-auto', "the drawer content", inside="body"
        )
        wait_no_toast(page)
        shot(page, "76b-email-message-drawer")
        page.get_by_role("button", name="Close").click()
        page.wait_for_selector('[role="dialog"]', state="detached")
        use_viewport(page, VIEWPORT)
        page.wait_for_timeout(400)

        # --- 77. Rendered campaign mail, button fully visible ------------------------------
        page.goto(f"{BASE}/email/log")
        page.wait_for_selector("[data-testid=email-log-table]")
        page.wait_for_selector("table tbody tr")
        scroll_scroller_to_top(page)
        page.get_by_test_id("email-log-template").select_option("campaign_launched")
        page.get_by_test_id("email-log-status").select_option("sent")
        page.wait_for_timeout(600)
        page.get_by_role("button", name="View").first.click()
        page.wait_for_selector("[data-testid=email-html-preview]")
        scroll_into_view(page, "[data-testid=email-html-preview]")
        assert_preview_shows_button(page, button="Open my review queue")
        wait_no_toast(page)
        clear_cut_at_drawer_bottom(page)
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
    print(f"\nPhase G screenshots done: 9 captured to {OUT}")


if __name__ == "__main__":
    main()
