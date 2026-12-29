#!/usr/bin/env python3
"""Phase J run 2 UI screenshots (140-144) with Playwright + system Chromium.

Captures the Settings → Production readiness card, the scheduler card, the Security section, the
`GET /metrics` exposition (rendered as text in a ``<pre>``), and the Postgres + worker compose
topology Mermaid diagram from the README.

Prerequisites: a running instance (the dev stack with ``admin`` / ``admin``), Playwright in the
venv at ``/tmp/pw`` and Chromium at ``/usr/bin/chromium``. The Mermaid diagram is rendered from a
CDN copy of mermaid (needs outbound HTTPS). Run from inside the canvas container:

    /tmp/pw/bin/python scripts/phase_j2_screenshots.py http://host.docker.internal:8098

Exits non-zero on any console error, failed API response or missing rendered text.
"""

from __future__ import annotations

import html
import http.cookiejar
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8098").rstrip("/")
OUT = Path(__file__).resolve().parent.parent / "docs" / "screenshots"
CHROMIUM = "/usr/bin/chromium"
ADMIN_PASSWORD = "admin"
OUT.mkdir(parents=True, exist_ok=True)

console_errors: list[str] = []
failed_responses: list[str] = []

_EXPECTED_CONSOLE_SUBSTRINGS = ("401 (Unauthorized)",)

# The README's Mermaid diagram source (kept in sync with the "Production deployment" section).
MERMAID_SOURCE = """flowchart LR
    Browser["Browser"] --> Caddy["Caddy reverse proxy<br/>automatic HTTPS (80/443)"]
    Caddy --> App["app :8095<br/>FastAPI + SPA · scale app=2"]
    App --> PG[("Postgres<br/>db")]
    Worker["worker<br/>python -m app.worker<br/>leased scheduler"] --> PG
    PG -- "leases / claims" --> App
    PG -- "leases / claims" --> Worker
"""


def _is_expected_console_error(text: str) -> bool:
    return any(needle in text for needle in _EXPECTED_CONSOLE_SUBSTRINGS)


class Client:
    def __init__(self) -> None:
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def request(self, method: str, path: str, body: dict | None = None) -> tuple[int, str | dict]:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(
            f"{BASE}{path}",
            data=data,
            method=method,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        try:
            with self.opener.open(req, timeout=60) as resp:
                raw = resp.read()
                return resp.status, json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            return exc.code, json.loads(raw) if raw else {}

    def get(self, path: str) -> tuple[int, str | dict]:
        return self.request("GET", path)

    def post(self, path: str, body: dict | None = None) -> tuple[int, str | dict]:
        return self.request("POST", path, body)


def shot(page: Page, name: str, must: list[str]) -> None:
    for text in must:
        assert page.get_by_text(text, exact=False).first.is_visible(), f"{name}: missing {text!r}"
    page.screenshot(path=OUT / f"{name}.png", full_page=False)
    print(f"  shot {name}")


def _browser_login(page: Page, username: str = "admin", password: str = ADMIN_PASSWORD) -> None:
    page.goto(f"{BASE}/login")
    page.wait_for_selector("input[autocomplete=username]")
    page.fill("input[autocomplete=username]", username)
    page.fill("input[autocomplete=current-password]", password)
    page.keyboard.press("Enter")
    page.wait_for_timeout(2200)
    assert "/login" not in page.url and "/change-password" not in page.url, (
        f"login failed: {page.url}"
    )


def _scroll_to(page: Page, selector: str) -> None:
    page.locator(selector).first.scroll_into_view_if_needed()
    page.wait_for_timeout(300)


def shot_metrics(page: Page) -> None:
    """Fetch /metrics and render it verbatim in a <pre> (it is plain text, not a SPA page)."""
    req = urllib.request.Request(f"{BASE}/metrics", method="GET", headers={"Accept": "text/plain"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        text = resp.read().decode("utf-8")
    assert "sia_build_info" in text and "sia_http_requests_total" in text, "metrics exposition"
    page.set_content(
        "<html><body style='margin:0;background:#0f172a;color:#e2e8f0;"
        "font-family:monospace;font-size:13px;line-height:1.5'>"
        f"<pre style='margin:0;padding:24px;white-space:pre-wrap'>{html.escape(text)}</pre>"
        "</body></html>"
    )
    page.wait_for_timeout(300)
    page.screenshot(path=OUT / "143-metrics.png", full_page=False)
    print("  shot 143-metrics")


def shot_mermaid(page: Page) -> None:
    """Render the README's Mermaid topology diagram with the CDN mermaid build."""
    doc = (
        "<html><body style='margin:0;display:flex;align-items:center;justify-content:center;"
        "min-height:100vh;background:#ffffff'>"
        "<script type='module'>"
        "import mermaid from 'https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs';"
        "mermaid.initialize({startOnLoad:false, theme:'neutral'});"
        f"mermaid.render('topology', {json.dumps(MERMAID_SOURCE)}).then((r) => "
        "{ document.body.innerHTML = r.svg; });"
        "</script>"
        "</body></html>"
    )
    page.goto("about:blank")
    page.set_content(doc)
    page.wait_for_selector("svg", timeout=30000)
    page.wait_for_timeout(500)
    page.screenshot(path=OUT / "144-topology.png", full_page=False)
    print("  shot 144-topology")


def main() -> None:
    client = Client()
    status, user = client.post("/api/auth/login", {"username": "admin", "password": ADMIN_PASSWORD})
    assert status == 200, f"login {status}"

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=CHROMIUM, headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()
        page.on(
            "console",
            lambda msg: (
                console_errors.append(msg.text)
                if msg.type == "error" and not _is_expected_console_error(msg.text)
                else None
            ),
        )
        page.on(
            "response",
            lambda resp: (
                failed_responses.append(f"{resp.status} {resp.url}") if resp.status >= 500 else None
            ),
        )

        _browser_login(page)

        # 140: the Production readiness card (near the bottom of Settings).
        page.goto(f"{BASE}/settings")
        page.wait_for_load_state("networkidle")
        page.wait_for_selector(
            "[data-testid=readiness-pass], [data-testid=readiness-warn], "
            "[data-testid=readiness-fail]"
        )
        _scroll_to(page, "text=Production readiness")
        shot(
            page,
            "140-readiness-card",
            ["Production readiness", "Secret key set", "Postgres database"],
        )

        # 141: the scheduler card.
        _scroll_to(page, "[data-testid=scheduler-status]")
        shot(page, "141-scheduler-card", ["Scheduler", "Tick interval", "sync_due", "email_pump"])

        # 142: the Security section.
        _scroll_to(page, "text=Security")
        shot(page, "142-settings-security", ["Security", "Secret key", "Encrypted columns"])

        # 143: metrics text + 144: the topology Mermaid diagram.
        shot_metrics(page)
        shot_mermaid(page)

        browser.close()

    if console_errors:
        print("console errors:", console_errors)
    if failed_responses:
        print("failed responses:", failed_responses)
    assert not console_errors, "console errors captured"
    assert not failed_responses, "failed API responses captured"
    print("done")


if __name__ == "__main__":
    main()
