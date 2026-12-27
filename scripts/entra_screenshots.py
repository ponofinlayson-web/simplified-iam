#!/usr/bin/env python3
"""Capture Phase C (Microsoft Entra ID) screenshots into docs/screenshots/.

Uses Playwright + system Chromium.

Prerequisites: the stack up with the mock tenant overlay
(`docker compose -f docker-compose.yml -f compose.mock-entra.yml up -d --build`) and
`scripts/live_entra_smoke.py` already run, so a synced Entra source and an OIDC session exist.

    uv venv /tmp/pw && uv pip install --python /tmp/pw/bin/python playwright
    /tmp/pw/bin/python scripts/entra_screenshots.py [base_url] [--only 30,41]

`--only` names the shots to capture (the other steps are skipped). `SIA_BROWSER_ARGS` holds extra
Chromium flags: a browser inside a container beside a host-published stack runs with BASE at its
public origin (http://localhost:8095, where the single sign-on callback returns) and
`SIA_BROWSER_ARGS="--host-resolver-rules=MAP localhost host.docker.internal"` so that origin
reaches the stack - a plain localhost in that container is some other process.
"""

from __future__ import annotations

import os
import shlex
import sys
from pathlib import Path

from playwright.sync_api import Page, Route, sync_playwright

BASE = (next((a for a in sys.argv[1:] if not a.startswith("--")), "http://localhost:8095")).rstrip(
    "/"
)
# `--only 30,41`: capture just the named shots; the other steps are skipped (they only navigate).
ONLY = (
    {int(n) for n in sys.argv[sys.argv.index("--only") + 1].split(",")}
    if "--only" in sys.argv
    else None
)
# Chromium flags beyond --no-sandbox. A browser inside a container beside a stack that is published
# on the host's localhost:8095 must keep BASE=http://localhost:8095 (the single sign-on callback
# returns to that origin) and map the name to the host: SIA_BROWSER_ARGS="--host-resolver-rules=MAP
# localhost host.docker.internal". A plain localhost in such a container is NOT the stack.
OUT = Path(__file__).resolve().parent.parent / "docs" / "screenshots"
CHROMIUM = "/usr/bin/chromium"
NEW_PASSWORD = "Admin-Pass-2026!"
OUT.mkdir(parents=True, exist_ok=True)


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


def want(*numbers: int) -> bool:
    return ONLY is None or any(number in ONLY for number in numbers)


def wait_loaded(page: Page, heading: str) -> None:
    """Wait for the page heading and until no skeleton pulse is left, then let the view settle."""
    page.wait_for_selector(f"text={heading}", timeout=40_000)
    page.wait_for_function(
        "document.querySelectorAll('.animate-pulse').length === 0", timeout=30_000
    )
    page.wait_for_timeout(800)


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


def shot(page: Page, name: str) -> None:
    page.wait_for_timeout(700)
    settle_overlay(page)
    page.screenshot(path=str(OUT / f"{name}.png"), full_page=False, animations="disabled")
    print(f"  saved {name}.png")


def login(page: Page, username: str, password: str) -> None:
    page.fill("input[autocomplete=username]", username)
    page.fill("input[autocomplete=current-password]", password)
    page.keyboard.press("Enter")
    page.wait_for_timeout(2400)


def login_admin(page: Page) -> None:
    """Log in as the bootstrap admin, handling a forced or already-done password rotation."""
    page.goto(f"{BASE}/login")
    page.wait_for_selector("input[autocomplete=username]")
    for password in ("admin", NEW_PASSWORD):
        login(page, "admin", password)
        if "/login" not in page.url:
            break
    if "/change-password" in page.url:
        page.fill("input[type=password] >> nth=0", "admin")
        page.fill("input[type=password] >> nth=1", NEW_PASSWORD)
        page.fill("input[type=password] >> nth=2", NEW_PASSWORD)
        page.keyboard.press("Enter")
        page.wait_for_timeout(2400)
        if "/login" in page.url:
            login(page, "admin", NEW_PASSWORD)
    page.wait_for_selector("text=Dashboard", timeout=20_000)


def _with_resolver_rule(args: list[str], rule: str) -> list[str]:
    """Add a Chromium host-resolver rule.

    A second --host-resolver-rules switch would replace the first, so rules join one switch.
    """
    out = list(args)
    for index, arg in enumerate(out):
        if arg.startswith("--host-resolver-rules="):
            out[index] = f"{arg}, {rule}"
            return out
    out.append(f"--host-resolver-rules={rule}")
    return out


def _mock_ip() -> str | None:
    """Container IP of the mock tenant (compose network only, no host port).

    None when the name already resolves - the run's container is attached to the stack's network,
    so the browser reaches the mock by name and no mapping rule is needed (a rule from another
    Docker daemon's container of the same name would point the browser at the wrong tenant).
    ``SIA_MOCK_ENTRA_CONTAINER`` names the container of the stack under test when it runs under
    another compose project (a worktree sandbox); the default is the main project's name.
    """
    import socket
    import subprocess

    try:
        socket.getaddrinfo("mock-entra", 80)
        return None
    except OSError:
        pass
    try:
        out = subprocess.run(
            [
                "sudo",
                "-n",
                "docker",
                "inspect",
                "-f",
                "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}",
                os.environ.get("SIA_MOCK_ENTRA_CONTAINER", "simplified-iam-mock-entra"),
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None


def run() -> None:
    with sync_playwright() as p:
        args = list(BROWSER_ARGS)
        # Where the compose service name does not resolve (a browser on the host), map it to the
        # container IP so the real authorize round trip completes. Chromium keeps only the last
        # --host-resolver-rules switch, so the rule joins the one SIA_BROWSER_ARGS may carry.
        mock_ip = _mock_ip()
        if mock_ip:
            args = _with_resolver_rule(args, f"MAP mock-entra {mock_ip}")
        browser = p.chromium.launch(executable_path=CHROMIUM, args=args)
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
        page = ctx.new_page()
        page.set_default_timeout(30_000)

        if want(*range(31, 40)):
            # --- Login screen with the Microsoft button -----------------------------
            page.goto(f"{BASE}/login")
            page.wait_for_selector("input[autocomplete=username]")
            page.wait_for_selector("text=Sign in with Microsoft")
            page.wait_for_timeout(1500)
            shot(page, "31-login-microsoft-button")

            login_admin(page)

            # --- Entra wizard, connection step -------------------------------------
            page.goto(f"{BASE}/sources/new")
            page.wait_for_selector("text=Step 1 of 5")
            page.locator("main button", has_text="Microsoft Entra ID").click()
            page.get_by_role("button", name="Continue").click()
            page.wait_for_selector("text=Step 2 of 5")
            page.fill("input[placeholder='Contoso production tenant']", "contoso-entra")
            tenant = "input[placeholder='00000000-0000-0000-0000-000000000000']"
            page.fill(f"{tenant} >> nth=0", "contoso.onmicrosoft.com")
            page.fill(f"{tenant} >> nth=1", "00000000-0000-0000-0000-0000000000001111")
            page.fill(
                "input[placeholder='Value of the app registration secret']", "mock-entra-secret"
            )
            page.evaluate("document.querySelector('main').scrollTo(0, 0)")
            page.wait_for_timeout(400)
            shot(page, "32-entra-wizard-connection")

            # --- Advanced options: graph base, authority, paging, group/app roles ---
            page.fill(
                "input[placeholder='https://graph.microsoft.com/v1.0']",
                "http://mock-entra:8080/v1.0",
            )
            page.fill(
                "input[placeholder='https://login.microsoftonline.com/{tenant}/v2.0']",
                "http://mock-entra:8080/{tenant}/v2.0",
            )
            page.wait_for_timeout(400)
            shot(page, "33-entra-wizard-advanced")

            page.get_by_role("button", name="Continue").click()
            page.wait_for_selector("text=Step 3 of 5")
            page.get_by_role("button", name="Continue").click()
            page.wait_for_selector("text=Step 4 of 5", timeout=20_000)
            page.get_by_role("button", name="Continue").click()
            page.wait_for_selector("text=Step 5 of 5", timeout=20_000)
            page.get_by_role("button", name="Test configuration").click()
            page.wait_for_timeout(3500)
            shot(page, "34-entra-wizard-review-test")

            # --- Sources list and the synced Entra source detail --------------------
            page.goto(f"{BASE}/sources")
            page.wait_for_timeout(2000)
            shot(page, "35-sources-entra-cards")

            page.get_by_role("link", name="contoso-entra").first.click()
            page.wait_for_timeout(2200)
            shot(page, "36-entra-source-detail-overview")
            page.get_by_role("tab", name="Accounts").click()
            page.wait_for_timeout(1400)
            shot(page, "37-entra-source-accounts")
            page.get_by_role("tab", name="Entitlements").click()
            page.wait_for_timeout(1400)
            shot(page, "38-entra-source-entitlements")

            # --- Identity profile auth mode ----------------------------------------
            page.goto(f"{BASE}/identities/profiles")
            page.wait_for_timeout(1800)
            page.locator("table tbody tr button").first.click()
            page.wait_for_timeout(1400)
            # The Field wrapper renders a bare <label> without htmlFor, so target the select by
            # its visible option text instead of by label.
            page.locator("select", has_text="Microsoft Entra ID").first.select_option("entra_oidc")
            page.wait_for_timeout(500)
            shot(page, "39-identity-profile-entra-mode")

        # --- Microsoft single sign-on end to end --------------------------------
        # The stub consent page auto-approves alice@contoso.example, so clicking the button
        # lands on the SPA callback and then - for the reviewer role - on My reviews. The
        # callback view redirects as soon as the session loads, so the session request is parked
        # (left unanswered) until shot 40 is taken. A blocking sleep inside the route handler
        # would hold up Playwright's own calls too: the shot landed after the redirect.
        if not want(40, 41):
            browser.close()
            return
        ctx.clear_cookies()
        page.goto(f"{BASE}/login")
        page.wait_for_selector("text=Sign in with Microsoft")

        parked: list[Route] = []
        parking = True

        def park_session(route: Route) -> None:
            if parking:
                parked.append(route)
            else:
                route.continue_()

        page.route("**/api/auth/me", park_session)
        page.get_by_role("link", name="Sign in with Microsoft").click()
        page.wait_for_url("**/auth/entra/callback", timeout=40_000)
        page.wait_for_selector("text=Finishing sign-in", timeout=20_000)
        shot(page, "40-entra-callback-finishing")
        parking = False
        for route in parked:
            route.continue_()
        parked.clear()
        page.unroute("**/api/auth/me", park_session)
        wait_loaded(page, "My reviews")
        shot(page, "41-entra-sso-alice-reviews")

        browser.close()


if __name__ == "__main__":
    run()
