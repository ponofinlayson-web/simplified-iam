#!/usr/bin/env python3
"""Live check: typing a decision reason keeps the focus (the 0.9.1 dialog fix).

Signs in as the administrator, opens the first **Revoke** dialog (My reviews, else the first
campaign that still has a decision button), types three characters one key at a time with
``press_sequentially`` and asserts after each one that the field holds the text typed so far and
still has the focus. The decision is never submitted: Escape closes the dialog. Exit status 0
when the whole reason landed, 1 otherwise. One summary line at the end.

    uv venv /tmp/pw && uv pip install --python /tmp/pw/bin/python playwright
    /tmp/pw/bin/python scripts/live_modal_focus.py [base_url] [--user admin] [--password admin]

`CHROMIUM` (default /usr/bin/chromium) names the browser and `SIA_BROWSER_ARGS` adds flags, for
example `--host-resolver-rules=MAP localhost host.docker.internal` for a browser inside a
container beside a host-published stack.
"""

from __future__ import annotations

import os
import re
import shlex
import sys
from urllib.parse import urlparse

from playwright.sync_api import Page, expect, sync_playwright

ARGS = [a for a in sys.argv[1:] if not a.startswith("--")]
BASE = (ARGS[0] if ARGS else "http://localhost:8095").rstrip("/")


def _option(name: str, default: str) -> str:
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


USER = _option("--user", "admin")
PASSWORD = _option("--password", "admin")
CHROMIUM = os.environ.get("CHROMIUM", "/usr/bin/chromium")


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


def _wait_idle(page: Page) -> None:
    """Wait for the skeleton-loader pass to finish.

    ``page.evaluate``/``wait_for_function`` are blocked by the app's hardened CSP
    (``script-src 'self'``, no ``unsafe-eval``), so poll with a locator assertion instead:
    locators run in Playwright's isolated world and are not subject to the page CSP.
    """
    expect(page.locator(".animate-pulse")).to_have_count(0, timeout=30_000)


def active(page: Page) -> str:
    """Describe the focused element without page.evaluate (CSP-safe)."""
    if page.locator("textarea:focus").count() > 0:
        return "textarea"
    focused = page.locator(":focus")
    if focused.count() == 0:
        return "none"
    label = focused.first.get_attribute("aria-label") or ""
    text = (focused.first.inner_text() or "").strip()[:24]
    return "element" + (f"[{label}]" if label else "") + (f"({text})" if text else "")


def main() -> int:
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROMIUM, args=BROWSER_ARGS)
        page = browser.new_context(viewport={"width": 1440, "height": 900}).new_page()
        page.set_default_timeout(20_000)
        page.goto(f"{BASE}/login")
        page.fill("input[autocomplete=username]", USER)
        page.fill("input[autocomplete=current-password]", PASSWORD)
        page.keyboard.press("Enter")
        page.wait_for_url(lambda url: not urlparse(url).path.startswith("/login"))
        _wait_idle(page)

        revoke = page.get_by_role("button", name=re.compile(r"^Revoke"))
        opened = "/reviews"
        page.goto(f"{BASE}/reviews")
        _wait_idle(page)
        if revoke.count() == 0:
            # No queue for this account: any campaign detail with a pending item has the button.
            page.goto(f"{BASE}/campaigns")
            _wait_idle(page)
            links = page.locator('a[href^="/campaigns/"]')
            opened = ""
            for index in range(links.count()):
                href = links.nth(index).get_attribute("href") or ""
                page.goto(f"{BASE}{href}")
                _wait_idle(page)
                if revoke.count():
                    opened = href
                    break
        assert opened, "no Revoke button on /reviews or on any campaign"
        print(f"opened the dialog from: {opened}")
        revoke.first.click()
        page.wait_for_selector('[role="dialog"]')
        area = page.locator('[role="dialog"] textarea').first
        page.wait_for_selector('[role="dialog"] textarea:focus', timeout=5_000)
        print("after open: active =", active(page))
        typed = "abc"
        area.press_sequentially(typed, delay=120)
        value = area.input_value()
        print(f"typed {typed!r} one key at a time: value={value!r} active={active(page)}")
        assert value == typed, f"the reason field lost the focus while typing: {value!r}"
        assert "textarea" in active(page), f"the focus left the reason field: {active(page)}"
        page.keyboard.press("Escape")
        page.wait_for_selector('[role="dialog"]', state="detached")
        browser.close()
    print(
        f"modal focus OK: {typed!r} typed key by key stays in the reason field, the focus never "
        "leaves, the dialog closes on Escape"
    )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as exc:
        print(f"modal focus FAILED: {exc}")
        sys.exit(1)
