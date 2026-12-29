#!/usr/bin/env python3
"""Phase O2 (delta aggregation) UI walkthrough + screenshots (180–189) with Playwright.

Seeds the scenario through the API — an Entra source and an LDAP source, each synced once in
full and once as a delta after a single-record change — then walks the surfaces the brief
names and asserts rendered text (per-shot MUST lists) rather than only the absence of errors:

    180-entra-delta-sync         Entra source detail Sync tab: the Mode column with a Delta
                                 badge on the latest run and a Full badge on the first
    181-sync-runs-delta-full     the global Sync runs page: the delta-vs-full Mode indicator
    182-delta-toggle             the Entra connection step: Delta aggregation toggle (on)
    183-entra-delta-state        Entra overview: the delta state card (graph delta, link, reset)
    184-ldap-delta-state         LDAP overview: the delta state card (watermark, mechanism)
    185-run-log-records-fetched  a delta run's drawer: records_fetched / records_changed and
                                 the "fetched N changed record(s)" log line
    186-ldap-delta-toggle        the LDAP connection step: Delta aggregation toggle (off)
    187-ldap-sync-mode-badges    LDAP source detail Sync tab: Delta/Full Mode badges
    188-delta-after-reset        the delta card after Force full sync (state cleared)
    189-delta-dark               the Entra delta card in dark mode

Prerequisites: a **fresh** stack with the mock-entra and mock-ldap overlays up and the admin
password still ``admin`` (this script never rotates it):

    docker compose -f compose.mock-entra.yml -f compose.mock-ldap.yml up -d --build
    /tmp/pw/bin/python scripts/phase_o2_delta_screenshots.py http://localhost:<port>

The mock hostnames (``mock-entra``, ``mock-ldap``) are the compose names the *app* resolves;
the script only talks to the app and to ``http://<mock host>:8080`` for the reset and the
touch endpoints, so run it where those names resolve, or pass SIA_MOCK_ENTRA_BASE /
SIA_MOCK_LDAP_BASE. Exits non-zero on any failed API response, missing rendered text, console
error or geometry check.
"""

from __future__ import annotations

import http.cookiejar
import json
import os
import subprocess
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
CONTAINER_PREFIX = os.environ.get("SIA_CONTAINER_PREFIX", "simplified-iam-")
TENANT = "contoso.onmicrosoft.com"
CLIENT_ID = "00000000-0000-0000-0000-0000000000001111"
CLIENT_SECRET = "mock-entra-secret"
LDAP_BIND_PASSWORD = "mock-ldap-password"
ENTRA_NAME = "Phase O2 Entra"
LDAP_NAME = "Phase O2 LDAP"
OUT.mkdir(parents=True, exist_ok=True)


def _mock_base(hostname: str, container_suffix: str, env_var: str) -> str:
    if os.environ.get(env_var):
        return os.environ[env_var]
    try:
        urllib.request.urlopen(f"http://{hostname}:8080/healthz", timeout=3).read()
        return f"http://{hostname}:8080"
    except (urllib.error.URLError, OSError, TimeoutError):
        pass
    ip = subprocess.run(
        [
            "sudo",
            "-n",
            "docker",
            "inspect",
            "-f",
            "{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}",
            CONTAINER_PREFIX + container_suffix,
        ],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.split()
    assert ip, (
        f"cannot reach {hostname} and container {CONTAINER_PREFIX + container_suffix} has no IP"
    )
    return f"http://{ip[0]}:8080"


MOCK_ENTRA_BASE = _mock_base("mock-entra", "mock-entra", "SIA_MOCK_ENTRA_BASE")
MOCK_LDAP_BASE = _mock_base("mock-ldap", "mock-ldap", "SIA_MOCK_LDAP_BASE")

jar = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))


def api(method: str, path: str, body=None, *, base: str = BASE):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        base + path,
        data=data,
        method=method,
        headers={
            "Accept": "application/json",
            **({"Content-Type": "application/json"} if data else {}),
        },
    )
    try:
        with opener.open(req, timeout=90) as resp:
            text = resp.read().decode()
            return resp.status, (json.loads(text) if text else None)
    except urllib.error.HTTPError as exc:
        text = exc.read().decode()
        try:
            return exc.code, json.loads(text) if text else None
        except json.JSONDecodeError:
            return exc.code, text


def wait_for_run(source_id: int) -> dict:
    deadline = time.time() + 120
    latest: dict = {}
    while time.time() < deadline:
        _, runs = api("GET", f"/api/syncs?source_id={source_id}")
        latest = ((runs or {}).get("items") or [{}])[0] if runs else {}
        if latest.get("status") in {"success", "failed"}:
            return latest
        time.sleep(1)
    return latest


def sync_now(source_id: int) -> dict:
    status, started = api("POST", f"/api/sources/{source_id}/sync")
    assert status == 202, f"sync of {source_id} not accepted: HTTP {status}"
    if (started or {}).get("status") in {"success", "failed"}:
        return started
    return wait_for_run(source_id)


def find_source(name: str) -> dict | None:
    status, listing = api("GET", "/api/sources?limit=200")
    for row in ((listing or {}).get("items", [])) if status == 200 else []:
        if row.get("name") == name:
            return row
    return None


def seed() -> dict:
    status, _ = api("POST", "/api/auth/login", {"username": "admin", "password": ADMIN_PASSWORD})
    assert status == 200, "admin/admin login failed during seed"

    status, reset = api("POST", "/admin/reset", base=MOCK_ENTRA_BASE)
    assert status == 200 and reset.get("users") == 3, f"mock-entra reset: {status} {reset}"
    status, reset = api("POST", "/admin/reset", base=MOCK_LDAP_BASE)
    assert status == 200 and reset.get("entries") == 5, f"mock-ldap reset: {status} {reset}"

    for name in (ENTRA_NAME, LDAP_NAME):
        source = find_source(name)
        if source is not None:
            status, _ = api("DELETE", f"/api/sources/{source['id']}")
            assert status == 204, f"could not remove previous {name}: HTTP {status}"

    # remove any other entra/ldap sources left by a prior smoke or screenshot run,
    # so their stale names can't shadow the "Delta"/"Full" badge assertions below.
    status, listing = api("GET", "/api/sources?limit=200")
    for row in ((listing or {}).get("items", [])) if status == 200 else []:
        if row.get("source_type") in ("entra", "ldap") and row.get("name") not in (
            ENTRA_NAME,
            LDAP_NAME,
        ):
            status, _ = api("DELETE", f"/api/sources/{row['id']}")
            assert status == 204, f"could not remove stale source {row['name']}: HTTP {status}"

    status, entra = api(
        "POST",
        "/api/sources",
        {
            "name": ENTRA_NAME,
            "description": "Delta aggregation via the Microsoft Graph /delta endpoints",
            "source_type": "entra",
            "is_authoritative": True,
            "connector_config": {
                "tenant_id": TENANT,
                "client_id": CLIENT_ID,
                "domain": "contoso.example",
                "graph_base": "http://mock-entra:8080/v1.0",
                "authority": f"http://mock-entra:8080/{TENANT}/v2.0",
                "page_size": 2,
                "include_groups": True,
                "include_app_roles": True,
                "include_directory_roles": True,
            },
            "connector_secret": CLIENT_SECRET,
        },
    )
    assert status in (200, 201), f"Entra source creation: HTTP {status} {entra}"
    entra_id = entra["id"]
    run = sync_now(entra_id)
    assert run.get("status") == "success" and run["stats"].get("full") is True, run.get("stats")
    # one record changes → the next sync is a delta fetching only that record
    status, _ = api(
        "POST",
        "/admin/users/user-bob/touch",
        {"jobTitle": "Finance director"},
        base=MOCK_ENTRA_BASE,
    )
    assert status == 200
    run = sync_now(entra_id)
    assert run.get("status") == "success" and run["stats"].get("delta") is True, run.get("stats")

    status, ldap = api(
        "POST",
        "/api/sources",
        {
            "name": LDAP_NAME,
            "description": "Delta aggregation via the LDAP modifyTimestamp high-water filter",
            "source_type": "ldap",
            "is_authoritative": False,
            "connector_config": {
                "url": "ldap://mock-ldap:389",
                "bind_dn": "cn=admin,dc=corp,dc=example,dc=com",
                "base_dn": "dc=corp,dc=example,dc=com",
                "account_attr": "uid",
                "filter": "(objectClass=posixAccount)",
                "delta_enabled": True,
            },
            "connector_secret": LDAP_BIND_PASSWORD,
        },
    )
    assert status in (200, 201), f"LDAP source creation: HTTP {status} {ldap}"
    ldap_id = ldap["id"]
    run = sync_now(ldap_id)
    assert run.get("status") == "success" and run["stats"].get("full") is True, run.get("stats")
    status, _ = api(
        "POST",
        "/admin/entries/alice/touch",
        {"cn": "Alice Anderson"},
        base=MOCK_LDAP_BASE,
    )
    assert status == 200
    run = sync_now(ldap_id)
    assert run.get("status") == "success" and run["stats"].get("delta") is True, run.get("stats")

    return {"entra": entra_id, "ldap": ldap_id}


# ---- Playwright helpers ---------------------------------------------------------------


def assert_no_cut_lines(page: Page) -> None:
    cut = page.evaluate(
        """() => {
          const main = document.querySelector('main');
          if (!main) return [];
          const box = main.getBoundingClientRect();
          const leaves = [...main.querySelectorAll(
            'input, select, textarea, button, td, th, h1, h2, h3, p, dt, dd, [role="switch"]')];
          const bad = [];
          for (const el of leaves) {
            const r = el.getBoundingClientRect();
            if (r.height === 0) continue;
            if (r.top >= box.bottom - 2) continue;
            // Only flag a bottom cut: content scrolled behind the fixed 64 px top
            // bar is covered by it, not clipped in the captured frame.
            if (r.bottom > box.bottom - 2) {
              const t = (el.textContent || el.value
                || el.getAttribute('aria-label') || '').trim().slice(0, 40);
              bad.push(`${el.tagName} '${t}' top=${Math.round(r.top)}`
                + ` bottom=${Math.round(r.bottom)}`);
            }
          }
          return bad.slice(0, 12);
        }"""
    )
    assert not cut, f"clipped elements in the frame: {cut}"


def scroll_main_to_top(page: Page, text: str) -> None:
    """Scroll the page <main> so the element carrying ``text`` sits at its top edge."""
    page.get_by_text(text, exact=True).first.evaluate(
        "el => el.scrollIntoView({block: 'start', behavior: 'instant'})"
    )
    page.wait_for_timeout(500)


def shot(page: Page, name: str, must: list[str]) -> None:
    for text in must:
        page.wait_for_selector(f"text={text} >> visible=true", timeout=20_000)
    page.wait_for_timeout(600)
    assert_no_cut_lines(page)
    page.screenshot(path=str(OUT / f"{name}.png"), full_page=False)
    print(f"  saved {name}.png  (must: {', '.join(must)})")


def login(page: Page) -> None:
    page.request.post(f"{BASE}/api/auth/logout")
    page.goto(f"{BASE}/login")
    page.wait_for_selector("input[autocomplete=username]")
    page.fill("input[autocomplete=username]", "admin")
    page.fill("input[autocomplete=current-password]", ADMIN_PASSWORD)
    page.keyboard.press("Enter")
    page.wait_for_timeout(2200)
    assert "/login" not in page.url and "/change-password" not in page.url, page.url


def goto_tab(page: Page, source_id: int, tab: str) -> None:
    page.goto(f"{BASE}/sources/{source_id}")
    page.wait_for_selector("text=Sync now", timeout=20_000)
    page.wait_for_timeout(600)
    if tab != "overview":
        page.click(f"[role=tab]:has-text('{tab}')")
        page.wait_for_timeout(900)


def main() -> None:
    ids = seed()

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROMIUM)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        console_errors: list[str] = []
        page.on(
            "console",
            lambda msg: (
                console_errors.append(msg.text)
                if msg.type == "error" and "401" not in msg.text
                else None
            ),
        )

        login(page)

        # 180 — Entra source detail Sync tab: the Mode column (Delta on the latest, Full first).
        goto_tab(page, ids["entra"], "Sync")
        shot(
            page,
            "o2-180-entra-delta-sync",
            ["Sync runs", "Newest first", "Mode", "Delta", "Full"],
        )

        # 181 — the global Sync runs page with the delta-vs-full Mode indicator.
        page.goto(f"{BASE}/syncs")
        page.wait_for_selector("text=Mode", timeout=20_000)
        page.wait_for_timeout(600)
        shot(page, "o2-181-sync-runs-delta-full", ["Mode", "Delta", "Full", "Trigger"])

        # 182 — Entra connection step: the Delta aggregation toggle (on by default).
        page.goto(f"{BASE}/sources/new")
        page.wait_for_selector('[data-testid="source-type-entra"]', timeout=20_000)
        page.click('[data-testid="source-type-entra"]')
        page.wait_for_timeout(400)
        page.click("button:has-text('Continue')")
        page.wait_for_selector("text=Delta aggregation", timeout=20_000)
        page.wait_for_timeout(600)
        switch = page.get_by_role("switch", name="Delta aggregation")
        assert switch.is_checked(), "the Entra delta toggle must default to on"
        scroll_main_to_top(page, "Delta aggregation")
        shot(
            page,
            "o2-182-delta-toggle",
            ["Delta aggregation", "Re-syncs fetch only changed", "Continue"],
        )

        # 183 — Entra overview delta state card (graph delta).
        goto_tab(page, ids["entra"], "overview")
        shot(
            page,
            "o2-183-entra-delta-state",
            [
                "Delta aggregation",
                "Force full sync",
                "Microsoft Graph delta query",
                "Stored",
                "On",
            ],
        )

        # 184 — LDAP overview delta state card (watermark).
        goto_tab(page, ids["ldap"], "overview")
        scroll_main_to_top(page, "Delta aggregation")
        shot(
            page,
            "o2-184-ldap-delta-state",
            ["Delta aggregation", "Force full sync", "modifyTimestamp filter", "Watermark"],
        )

        # 185 — a delta run's drawer: records_fetched / records_changed + the log line.
        goto_tab(page, ids["entra"], "Sync")
        page.click("tbody tr:first-child")
        page.wait_for_selector("text=records fetched", timeout=20_000)
        page.wait_for_selector("text=records changed", timeout=20_000)
        page.wait_for_timeout(600)
        shot(
            page,
            "o2-185-run-log-records-fetched",
            ["records fetched", "records changed", "delta", "fetched", "graph_delta"],
        )

        # 186 — LDAP connection step: the Delta aggregation toggle (off by default).
        page.goto(f"{BASE}/sources/new")
        page.wait_for_selector('[data-testid="source-type-ldap"]', timeout=20_000)
        page.click('[data-testid="source-type-ldap"]')
        page.wait_for_timeout(400)
        page.click("button:has-text('Continue')")
        page.wait_for_selector("text=Delta aggregation", timeout=20_000)
        page.wait_for_timeout(600)
        switch = page.get_by_role("switch", name="Delta aggregation")
        assert not switch.is_checked(), "the LDAP delta toggle must default to off"
        scroll_main_to_top(page, "Delta aggregation")
        shot(
            page,
            "o2-186-ldap-delta-toggle",
            ["Delta aggregation", "modifyTimestamp", "uSNChanged", "Continue"],
        )

        # 187 — LDAP source detail Sync tab: Delta/Full Mode badges.
        goto_tab(page, ids["ldap"], "Sync")
        shot(page, "o2-187-ldap-sync-mode-badges", ["Sync runs", "Mode", "Delta", "Full"])

        # 188 — the delta card after Force full sync (state cleared).
        goto_tab(page, ids["entra"], "overview")
        page.click('[data-testid="delta-force-full"]')
        page.wait_for_selector("text=Delta state cleared", timeout=20_000)
        page.wait_for_timeout(1200)
        shot(page, "o2-188-delta-after-reset", ["Delta aggregation", "None yet", "full snapshot"])

        # 189 — the Entra delta card in dark mode.
        page.evaluate("() => document.documentElement.classList.add('dark')")
        page.wait_for_timeout(600)
        shot(
            page,
            "o2-189-delta-dark",
            ["Delta aggregation", "Force full sync", "Microsoft Graph delta query"],
        )

        browser.close()

    assert not console_errors, f"console errors: {console_errors[:10]}"
    print("All Phase O2 delta screenshots captured.")


if __name__ == "__main__":
    main()
