#!/usr/bin/env python3
"""Phase O run 1 (connector pack) UI walkthrough + screenshots (170–179) with Playwright.

Seeds the scenario through the API (a SCIM directory, a Google Workspace domain and an HR
feed, all synced; the SCIM ``Security`` group privileged through the admin-only override),
then walks every surface the brief names as the real admin and asserts rendered text,
per-shot MUST lists and geometry rather than only the absence of console errors:

    170-wizard-type-tiles       /sources/new step 1: all six type tiles (SCIM 2.0 and Google
                                Workspace among them) with the delimited-file tile selected so
                                the HR quick-start shows beneath them
    171-scim-connection-test    SCIM wizard connection (bearer token, membership mode) and the
                                successful Test configuration with its step results (172 is the
                                preview table that follows it)
    172-scim-preview-rows       the mapped preview rows from page 1
    173-google-connection       Google Workspace connection: the service-account key file in its
                                write-only box, subject admin, roles toggle
    174-hr-preset-mapping       HR template applied: pre-filled mapping + authoritative identity
                                profile preview (department / title / location / manager / status)
    175-scim-detail-overview     SCIM source detail: groups, membership, pages, the service card
    175b-scim-correlation-uncorrelated  the same source's Correlation tab: the Uncorrelated
                                accounts card and why they stay uncorrelated (no rules, not
                                authoritative), the explanation whole
    176-scim-entitlements       SCIM Entitlements tab with the privileged badge on the one
                                group an admin marked privileged
    177-google-detail-overview   Google source detail: groups, admin roles, super admins
    42-webapi-wizard-type       Step 1 with the Web API tile selected and no preset chosen
    178-webapi-preset-picker    Web API tile: the preset picker with Workday RaaS and SAP
                                SuccessFactors
    178b/178c/178d              the preset chosen (step 1), step 2 with the pre-filled
                                endpoint, auth, paging and page size, step 3 with the record
                                path and field map
    179-scim-accounts-dark      SCIM Accounts tab in dark mode

Prerequisites: a **fresh** stack with the ``mock-scim`` and ``mock-google`` overlays up and the
admin password still ``admin`` (this script never rotates it):

    sudo -n docker compose --profile mock-scim --profile mock-google \\
        -f docker-compose.yml -f compose.mock-scim.yml -f compose.mock-google.yml up -d --build

    /tmp/pw/bin/python scripts/phase_o_screenshots.py [base_url]

The mock hostnames (``mock-scim``, ``mock-google``) are the compose names the *app* resolves;
the script itself only talks to the app and to ``http://<mock host>:8080`` for the mock reset
and the demo key, so run it where those names resolve, or pass SIA_MOCK_SCIM_BASE /
SIA_MOCK_GOOGLE_BASE. Exits non-zero if any console error, failed API response, missing
rendered text or geometry check fails.

Framing: the page scrolls inside ``main#main-content`` below a 64 px top bar, so every target
is scrolled to sit with clear space under that bar and asserted wholly inside the viewport (and
any inner scroller it belongs to). A step taller than the 900 px frame (170, 174, 175, 177, 178)
is captured at a taller viewport — ``fit_viewport`` — and 1440x900 is restored afterwards; 172
additionally asserts that the six-column preview table needs no horizontal scroll and sits
inside its card.
"""

from __future__ import annotations

import http.cookiejar
import json
import math
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8095").rstrip("/")
OUT = Path(__file__).resolve().parent.parent / "docs" / "screenshots"
REPO = OUT.parent.parent
CHROMIUM = "/usr/bin/chromium"
ADMIN_PASSWORD = "admin"
CONTAINER_PREFIX = os.environ.get("SIA_CONTAINER_PREFIX", "simplified-iam-app-")


def _mock_base(hostname: str, container: str) -> str:
    """``http://<compose hostname>:8080`` where it resolves, else the container's IP (the host
    cannot resolve compose names; the app inside the compose network can)."""
    env = {"mock-scim": "SIA_MOCK_SCIM_BASE", "mock-google": "SIA_MOCK_GOOGLE_BASE"}[hostname]
    if os.environ.get(env):
        return os.environ[env]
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
            container,
        ],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.split()
    assert ip, f"cannot reach {hostname} and container {container} has no IP"
    return f"http://{ip[0]}:8080"


MOCK_SCIM_BASE = _mock_base("mock-scim", CONTAINER_PREFIX + "mock-scim")
MOCK_GOOGLE_BASE = _mock_base("mock-google", CONTAINER_PREFIX + "mock-google")
SCIM_TOKEN = os.environ.get("SIA_SCIM_TOKEN", "mock-scim-token")
GOOGLE_SUBJECT = "admin@corp.example.com"
OUT.mkdir(parents=True, exist_ok=True)

SCIM_NAME = "Phase O SCIM directory"
GOOGLE_NAME = "Phase O Google Workspace"
HR_NAME = "Phase O HR feed"
PRIVILEGED_GROUP = "scim:group:Security"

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


def upload_csv(source_id: int, filename: str, csv_body: str) -> dict:
    boundary = "----siashots"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        "Content-Type: text/csv\r\n\r\n"
        f"{csv_body}\r\n"
        f"--{boundary}--\r\n"
    ).encode()
    req = urllib.request.Request(
        f"{BASE}/api/sources/{source_id}/upload",
        data=body,
        method="POST",
        headers={
            "Accept": "application/json",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
    )
    with opener.open(req, timeout=120) as resp:
        return json.loads(resp.read().decode())


def find_source(name: str) -> dict | None:
    status, listing = api("GET", "/api/sources?limit=100")
    for row in (listing or {}).get("items", []) if status == 200 else []:
        if row.get("name") == name:
            return row
    return None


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
    assert status == 202, f"sync of source {source_id} was not accepted: HTTP {status} {started}"
    if started.get("status") in {"success", "failed"}:
        return started
    return wait_for_run(source_id)


def all_rows(path: str) -> list[dict]:
    status, body = api("GET", path)
    assert status == 200, f"GET {path}: HTTP {status}"
    rows: list[dict] = []
    offset = 0
    while True:
        sep = "&" if "?" in path else "?"
        status, page = api("GET", f"{path}{sep}limit=200&offset={offset}")
        assert status == 200, f"GET {path} (offset {offset}): HTTP {status}"
        items = (page or {}).get("items", [])
        rows.extend(items)
        total = (page or {}).get("total", 0)
        if not items or offset + len(items) >= total:
            return rows
        offset += 200


def seed() -> dict:
    """Reset both mocks, (re)create the three sources, sync them, privilege one SCIM group."""
    status, _ = api("POST", "/api/auth/login", {"username": "admin", "password": ADMIN_PASSWORD})
    assert status == 200, "admin/admin login failed during seed (this script never rotates it)"

    status, reset = api("POST", "/admin/reset", base=MOCK_SCIM_BASE)
    assert status == 200 and reset.get("users") == 64, f"mock-scim reset failed: {status} {reset}"
    status, reset = api("POST", "/admin/reset", base=MOCK_GOOGLE_BASE)
    assert status == 200 and reset.get("users") == 24, f"mock-google reset failed: {status} {reset}"
    status, key = api("GET", "/admin/service-account", base=MOCK_GOOGLE_BASE)
    assert status == 200 and "private_key" in (key or {}), f"demo key: {status} {key}"
    google_secret = json.dumps(key)
    # The app dials the compose hostname; the mock's ``aud`` check must match what the app sends.
    app_google_base = os.environ.get("SIA_APP_GOOGLE_BASE", "http://mock-google:8080")

    existing = {name: find_source(name) for name in (SCIM_NAME, GOOGLE_NAME, HR_NAME)}
    for name, source in existing.items():
        if source is not None:
            status, _ = api("DELETE", f"/api/sources/{source['id']}")
            assert status == 204, f"could not remove the previous {name}: HTTP {status}"

    status, source = api(
        "POST",
        "/api/sources",
        {
            "name": SCIM_NAME,
            "description": "Users and groups published over SCIM by the identity provider",
            "source_type": "scim",
            "is_authoritative": False,
            "connector_config": {"base_url": MOCK_SCIM_BASE, "auth": {"type": "bearer"}},
            "connector_secret": SCIM_TOKEN,
        },
    )
    assert status == 201, f"SCIM source creation failed: HTTP {status} {source}"
    scim = source
    run = sync_now(scim["id"])
    assert run.get("status") == "success", f"SCIM sync failed: {run.get('error')}"
    assert run["stats"].get("accounts_seen") == 64, run.get("stats")

    status, source = api(
        "POST",
        "/api/sources",
        {
            "name": GOOGLE_NAME,
            "description": "Users, groups and admin roles from the Directory API",
            "source_type": "google_workspace",
            "is_authoritative": False,
            "connector_config": {
                "subject_email": GOOGLE_SUBJECT,
                "domain": "corp.example.com",
                "token_url": app_google_base + "/token",
                "directory_base": app_google_base + "/admin/directory/v1",
            },
            "connector_secret": google_secret,
        },
    )
    assert status == 201, f"Google source creation failed: HTTP {status} {source}"
    google = source
    run = sync_now(google["id"])
    assert run.get("status") == "success", f"Google sync failed: {run.get('error')}"
    assert run["stats"].get("accounts_seen") == 23, run.get("stats")
    assert run["stats"].get("super_admins") == 1, run.get("stats")

    # The one privileged SCIM group: a manual, admin-only decision (never a connector rule).
    entitlements = all_rows(f"/api/entitlements?source_id={scim['id']}")
    security = next((e for e in entitlements if e["name"] == PRIVILEGED_GROUP), None)
    assert security is not None, PRIVILEGED_GROUP
    if not security.get("is_privileged"):
        status, _ = api("PUT", f"/api/entitlements/{security['id']}", {"is_privileged": True})
        assert status == 200, f"privileging {PRIVILEGED_GROUP} failed: HTTP {status}"

    # The HR feed from the shipped sample, through the template config + authoritative profile.
    presets = api("GET", "/api/sources/presets")[1] or {}
    hr = next((p for p in presets.get("items", []) if p["code"] == "hr_feed"), None)
    assert hr, "the HR template preset is missing"
    status, source = api(
        "POST",
        "/api/sources",
        {
            "name": HR_NAME,
            "source_type": "delimited_file",
            "is_authoritative": hr["is_authoritative"],
            "connector_config": hr["config"],
            "correlation_config": hr["correlation_config"],
        },
    )
    assert status == 201, f"HR source creation failed: HTTP {status} {source}"
    hr_source = source
    profile = {k: v for k, v in hr["identity_profile"].items() if k != "source_id"}
    if hr_source.get("identity_profile_id"):
        api("PUT", f"/api/identity-profiles/{hr_source['identity_profile_id']}", profile)
    else:
        api("POST", "/api/identity-profiles", {**profile, "source_id": hr_source["id"]})
    sample = (REPO / "docs" / "samples" / "hr-feed.csv").read_text(encoding="utf-8")
    upload_csv(hr_source["id"], "hr-feed.csv", sample)
    run = wait_for_run(hr_source["id"])
    assert run.get("status") == "success", f"HR sync failed: {run.get('error')}"

    return {
        "scim": scim,
        "google": google,
        "google_secret": google_secret,
        "app_google_base": app_google_base,
        "hr": hr_source,
    }


# ---- Playwright helpers ------------------------------------------------------------------------


def assert_no_cut_lines(page: Page) -> None:
    """No text line or control straddles the page scroller's top edge (under the top bar) or
    the viewport's bottom edge: a half-visible line reads as a clipped one."""
    cut = page.evaluate(
        """() => {
          const main = document.querySelector('main');
          const box = main.getBoundingClientRect();
          const LEAF = """
        + LEAF_JS
        + """;
          const cutAt = (edge) => [...main.querySelectorAll('*')]
            .filter((node) => {
              if (!LEAF(node)) return false;
              const r = node.getBoundingClientRect();
              return r.height > 0 && r.top < edge - 1 && r.bottom > edge + 1;
            })
            .map((node) => node.tagName + ' ' + node.textContent.trim().slice(0, 40));
          return {top: cutAt(box.top), bottom: cutAt(box.bottom)};
        }"""
    )
    assert not cut["top"] and not cut["bottom"], f"lines cut by the frame edges: {cut}"
    print("  asserted no line is cut by the top bar or the bottom edge")


def reveal_inner_scroller_lines(page: Page) -> None:
    """Every inner scroller (the sidebar nav, a card body, the uncorrelated table's own box)
    ends on a gap between its items: a leaf one of its edges cuts in half is moved out of the
    frame by scrolling that scroller — down past its bottom edge, up past its top edge — so the
    item next to it stays whole and the edge falls in the item's padding or on a row boundary.
    ``assert_no_cut_lines`` only looks at the page scroller, so these need a pass of their own."""
    moved = page.evaluate(
        """() => {
          const LEAF = """
        + LEAF_JS
        + """;
          const out = [];
          const cutAt = (node, edge) => [...node.querySelectorAll('*')].filter((leaf) => {
            if (!LEAF(leaf)) return false;
            const r = leaf.getBoundingClientRect();
            if (r.height <= 2) return false;
            const box = node.getBoundingClientRect();
            if (edge === 'top') return r.top < box.top - 1 && r.bottom > box.top + 1;
            return r.top < box.bottom - 1 && r.bottom > box.bottom + 1;
          });
          for (const node of document.querySelectorAll('*')) {
            if (node === document.querySelector('main')) continue;
            if (node.scrollHeight <= node.clientHeight + 10
                || !/(auto|scroll)/.test(getComputedStyle(node).overflowY)) continue;
            for (let pass = 0; pass < 12; pass++) {
              const box = node.getBoundingClientRect();
              const topCut = cutAt(node, 'top');
              const bottomCut = cutAt(node, 'bottom');
              if (!topCut.length && !bottomCut.length) break;
              if (topCut.length) {
                // reveal the cut line whole: the scroller moves up until the lowest cut leaf
                // starts at its top edge
                const highest = Math.max(...topCut.map((l) => l.getBoundingClientRect().top));
                node.scrollTop -= box.top - highest;
                out.push('top ' + topCut.map((l) => l.textContent.trim().slice(0, 24)));
              } else {
                // the cut leaf's top is above the bottom edge: scroll down by exactly that
                // distance so it begins at the edge (hidden) and the row above ends whole
                const lowest = Math.min(...bottomCut.map((l) => l.getBoundingClientRect().top));
                node.scrollTop += box.bottom - lowest;
                out.push('bottom ' + bottomCut.map((l) => l.textContent.trim().slice(0, 24)));
              }
            }
          }
          return out;
        }"""
    )
    if moved:
        print(f"  revealed lines an inner scroller cut: {moved}")
    page.wait_for_timeout(200)


def assert_ends_in_whitespace(page: Page, path: str, box: dict) -> None:
    """Nothing begins at the frame's bottom edge: over the ``main`` column every pixel column
    of the last 8 rows keeps one colour, so no border, shadow or sliver of a next element starts
    there (a card's own surface may run to the edge; a line across it may not). Checked on the
    saved pixels, which is what a reader sees."""
    from PIL import Image

    image = Image.open(path).convert("RGB")
    left, right = int(box["left"]), int(box["right"])
    bottom = int(box["bottom"])
    strip = image.crop((left, bottom - 8, right, bottom))
    pixels = strip.load()
    starts = [x for x in range(strip.width) if len({pixels[x, y] for y in range(strip.height)}) > 1]
    assert not starts, (
        f"{len(starts)} pixel column(s) change colour within the frame's last 8 rows"
        f" (first at x={starts[0] if starts else None}): a border, shadow or sliver starts there"
    )
    print("  asserted nothing starts at the bottom edge (last 8 rows flat per column)")


def shot(page: Page, name: str, must: list[str]) -> None:
    """Save one screenshot after asserting every MUST string is rendered and no line is cut
    by the top bar or the bottom edge."""
    for text in must:
        page.wait_for_selector(f"text={text}", timeout=20_000)
    page.wait_for_timeout(700)
    reveal_inner_scroller_lines(page)
    assert_no_cut_lines(page)
    box = page.evaluate(
        """() => {
          const r = document.querySelector('main').getBoundingClientRect();
          const c = Math.ceil, f = Math.floor;
          return {left: c(r.left), right: f(r.right), bottom: f(r.bottom)};
        }"""
    )
    path = str(OUT / f"{name}.png")
    page.screenshot(path=path, full_page=False)
    assert_ends_in_whitespace(page, path, box)
    print(f"  saved {name}.png  (must: {', '.join(must)})")


def login(page: Page, username: str = "admin", password: str = ADMIN_PASSWORD) -> None:
    page.request.post(f"{BASE}/api/auth/logout")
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


_CONTROL_XPATH = (
    "xpath=following-sibling::*[1][self::input or self::textarea]"
    " | following-sibling::*[1]//input | following-sibling::*[1]//textarea"
)


def field_input(page: Page, label: str):
    """The input/textarea right after a ``Field`` label (the label carries no htmlFor; the
    sibling is either the control itself or a wrapper around it)."""
    return page.locator("label", has_text=label).locator(_CONTROL_XPATH).first


def wait_no_toast(page: Page) -> None:
    page.wait_for_function(
        "() => ![...document.querySelectorAll('[role=status]')].some(t => t.offsetParent !== null)",
        timeout=15_000,
    )


"""The layout this script frames against: the 64 px ``Topbar`` is a flex sibling *above* the
page scroller ``main#main-content`` (``AppShell``), so ``main``'s top edge is already below it.
Targets are placed ``TOPBAR_CLEAR`` px under that edge and kept ``EDGE_CLEAR`` px above the
bottom, measured against the page scroller *and* any inner scroller (card body, table wrapper)."""
TOPBAR_CLEAR = 24  # preferred clear space under the top bar (placement)
MIN_TOPBAR_CLEAR = 8  # the least clear space a framed element may keep after edge fixing
EDGE_CLEAR = 16
# A text line or a control: what a frame edge must never cut in half (JS, inlined below).
LEAF_JS = """(node) => {
  const hasText = [...node.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim());
  return hasText || node.matches(
    'input, select, textarea, button, img, svg, [role="radio"], [role="switch"], td, th');
}"""
VIEWPORT = {"width": 1440, "height": 900}
MAX_VIEWPORT_HEIGHT = 1400
MIN_FRAME_HEIGHT = 300  # a one-card frame (175b: the tab bar and the explanation) may be short

_GEOMETRY_JS = """
(el, [clearTop, clearBottom, minTop]) => {
  const box = (e) => {
    const b = e.getBoundingClientRect();
    return {top: Math.round(b.top), bottom: Math.round(b.bottom),
            left: Math.round(b.left), right: Math.round(b.right)};
  };
  const main = document.querySelector('main');
  const inner = [];
  for (let node = el.parentElement; node; node = node.parentElement) {
    if (node !== main && node.scrollHeight > node.clientHeight + 10
        && /(auto|scroll)/.test(getComputedStyle(node).overflowY)) {
      inner.push(node);
    }
  }
  const page = box(main);
  const top = Math.max(page.top + minTop, ...inner.map((n) => box(n).top + 8));
  const bottom = Math.min(page.bottom - clearBottom, ...inner.map((n) => box(n).bottom - 8));
  const er = box(el);
  return {el: er, page, inner: inner.map(box), viewTop: top, viewBottom: bottom,
          fits: er.top >= top - 1 && er.bottom <= bottom + 1,
          scrollTop: main.scrollTop, scrollHeight: main.scrollHeight,
          clientHeight: main.clientHeight};
}
"""


def assert_inside(page: Page, selector: str, label: str, clear_bottom: int = EDGE_CLEAR) -> None:
    """Fail unless the element sits wholly inside the page scroller's visible box *and* every
    inner scroller it belongs to, with clear space under the top bar and above the bottom
    (``clear_bottom``: less when the gap to the next element is all the room there is)."""
    handle = page.locator(selector).first.element_handle(timeout=10_000)
    assert handle is not None, f"{label}: no element for {selector}"
    box = handle.evaluate(_GEOMETRY_JS, [TOPBAR_CLEAR, clear_bottom, MIN_TOPBAR_CLEAR])
    assert box and box["fits"], f"{label} not fully in view for its screenshot: {box}"
    print(
        f"  asserted {label} fully in view: y={box['el']['top']}..{box['el']['bottom']}"
        f" (viewport {box['viewTop']}..{box['viewBottom']},"
        f" {len(box['inner'])} inner scroller(s))"
    )


def assert_must_in_view(page: Page, must: list[str]) -> None:
    """Every MUST string is rendered inside the frame: of the page-scroller elements that carry
    the text, the smallest (the leaf the reader sees) is wholly in view — not merely in the DOM."""
    for text in must:
        locator = page.locator("main").get_by_text(text)
        count = locator.count()
        assert count > 0, f"MUST {text!r} is not rendered inside the page"
        boxes = []
        for index in range(count):
            handle = locator.nth(index).element_handle()
            box = handle.evaluate(_GEOMETRY_JS, [TOPBAR_CLEAR, EDGE_CLEAR, MIN_TOPBAR_CLEAR])
            area = (box["el"]["bottom"] - box["el"]["top"]) * (
                box["el"]["right"] - box["el"]["left"]
            )
            if box["el"]["bottom"] - box["el"]["top"] >= 8:  # not an <option> (no box) or a sliver
                boxes.append((area, box))
        assert boxes, f"MUST {text!r} is not rendered as visible text inside the page"
        _, box = min(boxes, key=lambda item: item[0])
        assert box["fits"], f"MUST {text!r} not fully in view for its screenshot: {box}"
        print(
            f"  asserted MUST {text!r} fully in view: y={box['el']['top']}..{box['el']['bottom']}"
            f" (viewport {box['viewTop']}..{box['viewBottom']})"
        )


def assert_table_fits(page: Page, selector: str, label: str) -> None:
    """A table's scroll wrapper needs no horizontal scroll and sits inside its card: every
    column is visible at the capture width and no cell overflows its column."""
    box = page.locator(selector).first.evaluate(
        """(wrapper) => {
          const r = (e) => e.getBoundingClientRect();
          const card = wrapper.closest('section') || wrapper.parentElement;
          const cells = [...wrapper.querySelectorAll('th, td')];
          const overflowing = cells.filter((cell) => cell.scrollWidth > cell.clientWidth + 1)
            .map((cell) => cell.textContent.trim());
          return {
            clientWidth: wrapper.clientWidth, scrollWidth: wrapper.scrollWidth,
            right: Math.round(r(wrapper).right), cardRight: Math.round(r(card).right),
            overflowing,
          };
        }"""
    )
    assert box["scrollWidth"] <= box["clientWidth"], f"{label} scrolls horizontally: {box}"
    assert box["right"] <= box["cardRight"], f"{label} overflows its card: {box}"
    assert not box["overflowing"], f"{label} has overflowing cells {box['overflowing']}: {box}"
    print(
        f"  asserted {label} fits: scrollWidth {box['scrollWidth']} <= clientWidth"
        f" {box['clientWidth']}, right edge {box['right']} inside the card ({box['cardRight']}),"
        " no overflowing cell"
    )


def fit_viewport(page: Page, selector: str, edge: str = "bottom") -> None:
    """Grow the 1440x900 viewport (never below 900) so the target's ``edge`` fits: a page taller
    than the viewport cannot frame a target whole by scrolling alone. ``edge="top"`` makes the
    frame end exactly where the element begins, so a page that continues below it is cut in the
    gap above that element, never through a line."""
    need = page.locator(selector).first.evaluate(
        """(el, edge) => {
          const main = document.querySelector('main');
          const r = el.getBoundingClientRect();
          if (edge === 'top') return Math.ceil(r.top + main.scrollTop);
          const want = r.bottom + main.scrollTop + 16;
          const whole = main.scrollHeight + main.getBoundingClientRect().top;  // the page end
          // a page that ends just below the target is shown whole
          return Math.ceil(Math.max(want, Math.min(whole, want + 240)));
        }""",
        edge,
    )
    # a frame may end just above its target (175b is the tab bar and one card: ~420 px)
    floor = MIN_FRAME_HEIGHT if edge == "top" else VIEWPORT["height"]
    height = max(floor, min(MAX_VIEWPORT_HEIGHT, int(need)))
    page.set_viewport_size({"width": VIEWPORT["width"], "height": height})
    page.wait_for_timeout(250)
    print(f"  viewport 1440x{height} for {selector} ({edge} at {need})")


def restore_viewport(page: Page) -> None:
    if page.viewport_size != VIEWPORT:
        page.set_viewport_size(VIEWPORT)
        page.wait_for_timeout(250)


def frame_above(page: Page, selector: str, top_selector: str, pad: int = 0) -> None:
    """End the frame where ``selector`` begins (``pad`` px *before* it, so the gap under the
    card above is inside the frame) and start it at ``top_selector``. The size is
    fitted, the page scrolled, and then the frame is re-sized from the *final* scroll position:
    ``scroll_into_view`` reveals a line under the top bar by scrolling up after the fit, so a
    single pass left the heading dangling a few pixels above the edge."""
    fit_viewport(page, selector, edge="top")
    scroll_into_view(page, top_selector)
    for _ in range(2):
        top = page.locator(selector).first.evaluate("(el) => el.getBoundingClientRect().top")
        edge = page.evaluate("() => document.querySelector('main').getBoundingClientRect().bottom")
        if top - pad >= edge:
            break
        height = max(
            MIN_FRAME_HEIGHT, int(page.viewport_size["height"] - math.ceil(edge - top)) - pad
        )
        page.set_viewport_size({"width": VIEWPORT["width"], "height": height})
        page.wait_for_timeout(250)
        print(f"  viewport 1440x{height}: the frame ends {pad}px before {selector} begins")
    assert top - pad >= edge, (
        f"{selector} starts at {top:.0f}, less than {pad}px above the frame's bottom edge"
        f" {edge:.0f}"
    )
    print(
        f"  framed above {selector}: it starts at {top:.0f}, the frame ends at {edge:.0f}"
        f" ({top - edge:.0f}px of gap inside the frame)"
    )


def frame_between(
    page: Page,
    top_selector: str,
    bottom_selector: str,
    pad: int = 16,
    bottom_edge: str = "bottom",
) -> None:
    """Start the frame at ``top_selector`` (``TOPBAR_CLEAR`` under the top bar) and end it
    ``pad`` px below ``bottom_selector``'s bottom border (``bottom_edge="top"``: ``pad`` px
    *below where it begins*, for a sticky footer that sits at every frame's bottom), growing
    the viewport (≤ the cap) by what the bottom exceeds the current frame. ``fit_viewport``
    measures from the page top, so it cannot size a frame that starts half-way down a long
    step."""
    scroll_into_view(page, top_selector)
    for _ in range(2):
        over = page.locator(bottom_selector).first.evaluate(
            """(el, [pad, fromTop]) => {
              const edge = document.querySelector('main').getBoundingClientRect().bottom;
              const r = el.getBoundingClientRect();
              return Math.ceil((fromTop ? r.top : r.bottom) + pad - edge);
            }""",
            [pad, bottom_edge == "top"],
        )
        if over <= 0:
            break
        height = page.viewport_size["height"] + over
        assert height <= MAX_VIEWPORT_HEIGHT, (
            f"{bottom_selector} would need 1440x{height} from {top_selector}: over the cap"
        )
        page.set_viewport_size({"width": VIEWPORT["width"], "height": height})
        page.wait_for_timeout(250)
        scroll_into_view(page, top_selector)
        print(f"  viewport 1440x{height}: {top_selector} under the bar, {bottom_selector} whole")
    assert_inside(page, bottom_selector, bottom_selector)


_SCROLL_JS = (
    """(el, [clearTop, minTop]) => {
  const main = document.querySelector('main');
  const inner = [];
  for (let node = el.parentElement; node; node = node.parentElement) {
    if (node !== main && node.scrollHeight > node.clientHeight + 10
        && /(auto|scroll)/.test(getComputedStyle(node).overflowY)) {
      inner.push(node);
    }
  }
  if (main.scrollHeight <= main.clientHeight) {
    main.scrollTo({top: 0, behavior: 'instant'});
  } else {
    const shift = el.getBoundingClientRect().top - main.getBoundingClientRect().top;
    main.scrollTo({top: main.scrollTop + shift - clearTop, behavior: 'instant'});
  }
  for (const node of inner) {
    node.scrollTop += el.getBoundingClientRect().top - node.getBoundingClientRect().top - 8;
  }
  const isLeaf = """
    + LEAF_JS
    + """;
  const leaves = [...main.querySelectorAll('*')].filter(isLeaf);
  const describe = (node) => {
    const r = node.getBoundingClientRect();
    return node.tagName + ' ' + Math.round(r.top) + '..' + Math.round(r.bottom) + ' '
      + node.textContent.trim().slice(0, 40);
  };
  // A line the top bar cuts in half is revealed whole: the page moves down until the highest cut
  // element starts at the scroller's top edge (whatever sits above it is then hidden). Repeat:
  // the element above it may now be cut in turn.
  let revealed = [];
  for (let pass = 0; pass < 6; pass++) {
    const box = main.getBoundingClientRect();
    const cut = leaves.filter((node) => {
      const r = node.getBoundingClientRect();
      return r.height > 2 && r.top < box.top - 1 && r.bottom > box.top + 1;
    });
    if (!cut.length) break;
    revealed = cut.map(describe);
    main.scrollTop -= box.top
      - Math.min(...cut.map((node) => node.getBoundingClientRect().top));
  }
  // A line the bottom edge cuts in half is reported with the height that would show it whole;
  // the caller grows the viewport by that much (scrolling cannot: the top is already framed).
  const box = main.getBoundingClientRect();
  const bottomCut = leaves.filter((node) => {
    const r = node.getBoundingClientRect();
    return r.height > 2 && r.top < box.bottom - 1 && r.bottom > box.bottom + 1;
  });
  const lowest = Math.max(...bottomCut.map((node) => node.getBoundingClientRect().bottom));
  return {revealed, bottomCut: bottomCut.map(describe),
          grow: bottomCut.length ? Math.ceil(lowest - box.bottom) : 0};
}"""
)


def scroll_into_view(page: Page, selector: str) -> None:
    """Frame ``selector`` against the page scroller (``main``): ``TOPBAR_CLEAR`` px under the top
    bar after scrolling any inner scroller it belongs to; a page that fits is scrolled to top.
    A line the top bar would cut is revealed whole, and the viewport grows until no line is cut
    by the bottom edge either (capped at ``MAX_VIEWPORT_HEIGHT``)."""
    for _ in range(6):
        moved = page.locator(selector).first.evaluate(_SCROLL_JS, [TOPBAR_CLEAR, MIN_TOPBAR_CLEAR])
        if moved["revealed"]:
            print(f"  revealed a line the top bar would have cut: {moved['revealed'][:2]}")
        if not moved["grow"]:
            break
        height = page.viewport_size["height"] + moved["grow"]
        if height > MAX_VIEWPORT_HEIGHT:
            print(
                f"  cannot grow past {MAX_VIEWPORT_HEIGHT}px for {selector}:"
                f" {moved['bottomCut'][:2]}"
            )
            break
        page.set_viewport_size({"width": VIEWPORT["width"], "height": height})
        page.wait_for_timeout(250)
        print(
            f"  viewport grew to 1440x{height} so the bottom edge cuts no line"
            f" (above {moved['bottomCut'][0]})"
        )
    page.wait_for_timeout(350)


def settle_scroll(page: Page) -> None:
    """Wait until the page scroller stops moving (the app scrolls smoothly after a tab click)."""
    page.wait_for_function(
        """() => new Promise((done) => {
          const main = document.querySelector('main');
          const start = main.scrollTop;
          setTimeout(() => done(Math.abs(main.scrollTop - start) < 1), 150);
        })""",
        timeout=5_000,
    )


def frame_rows(page: Page, top_selector: str, row_selector: str) -> None:
    """Frame a table page taller than the viewport: the last row that still leaves ``top_selector``
    clear under the top bar ends exactly at the bottom edge, so the next row starts at the edge
    instead of being cut in half. When the page top is the frame top (nothing to scroll), the
    viewport is sized to end at that row instead. Everything is measured in one evaluate, after
    the scroller has settled, so a smooth scroll in flight cannot skew the row positions."""
    settle_scroll(page)
    top = page.locator(top_selector).first.element_handle()
    rows = page.locator(row_selector).element_handles()
    assert top is not None and rows, f"no {row_selector} row or no {top_selector} to frame"
    plan = top.evaluate(
        """(top, [rows, clearTop]) => {
          const main = document.querySelector('main');
          const mainTop = main.getBoundingClientRect().top;
          const content = (y) => y - mainTop + main.scrollTop;
          const topContent = content(top.getBoundingClientRect().top);
          const bottoms = rows.map((row) => content(row.getBoundingClientRect().bottom));
          const room = main.clientHeight - clearTop;
          const fits = bottoms.filter((bottom) => bottom - topContent <= room);
          if (!fits.length) return null;
          const last = fits[fits.length - 1];
          return {count: bottoms.length, fits: fits.length, last,
                  scrollTop: last - main.clientHeight};
        }""",
        [rows, TOPBAR_CLEAR],
    )
    assert plan is not None, f"no {row_selector} row fits under {top_selector}"
    if (
        plan["scrollTop"] < 0
    ):  # the page top is the frame top: end the frame at the last fitting row
        # floor, not ceil: a half-pixel of the next row inside the frame paints as a sliver of
        # its cells under the edge (the row's own 1 px bottom border is all that is lost).
        height = max(600, min(MAX_VIEWPORT_HEIGHT, int(math.floor(plan["last"] + 64))))
        page.set_viewport_size({"width": VIEWPORT["width"], "height": height})
        page.wait_for_timeout(250)
        plan["scrollTop"] = 0
        print(
            f"  viewport 1440x{height}: rows 1..{plan['fits']} of {plan['count']},"
            " the last ending at the bottom edge"
        )
    else:
        print(
            f"  framed rows 1..{plan['fits']} of {plan['count']},"
            " the last ending at the bottom edge"
        )
    page.evaluate(
        "(y) => document.querySelector('main').scrollTo({top: y, behavior: 'instant'})",
        plan["scrollTop"],
    )
    page.wait_for_timeout(350)
    # No row may begin above the bottom edge: that is the sliver the frame was sized to avoid.
    first_cut = page.locator(row_selector).evaluate_all(
        """(rows) => {
          const edge = document.querySelector('main').getBoundingClientRect().bottom;
          const cut = rows.filter((row) => {
            const r = row.getBoundingClientRect();
            return r.top < edge - 0.5 && r.bottom > edge + 0.5;
          });
          return cut.length ? cut[0].getBoundingClientRect().top - edge : null;
        }"""
    )
    assert first_cut is None, f"a row is cut by the bottom edge (starts {first_cut:.1f}px above it)"


def assert_dark(page: Page) -> None:
    assert page.evaluate("document.documentElement.classList.contains('dark')"), (
        "dark mode did not switch on"
    )
    print("  asserted the document is in dark mode")


def main() -> None:
    seeded = seed()
    print(
        f"seeded: SCIM #{seeded['scim']['id']}, Google #{seeded['google']['id']}, "
        f"HR #{seeded['hr']['id']}"
    )
    console_errors: list[str] = []
    api_failures: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROMIUM, args=["--no-sandbox"])
        ctx = browser.new_context(viewport=VIEWPORT, device_scale_factor=1)
        page = ctx.new_page()
        page.set_default_timeout(25_000)
        page.on(
            "console",
            lambda msg: (
                console_errors.append(msg.text)
                if msg.type == "error"
                and "401" not in msg.text
                and "Failed to load user resource" not in msg.text
                else None
            ),
        )
        page.on("pageerror", lambda exc: console_errors.append(f"pageerror: {exc}"))
        # The shell polls /auth/me while signed out: one 401 on /login is expected.
        expected_failures = {("401", "/api/auth/me")}

        def on_response(resp) -> None:
            if resp.status < 400 or "/api/" not in resp.url:
                return
            path = urllib.parse.urlparse(resp.url).path
            if (str(resp.status), path) in expected_failures:
                return
            api_failures.append(f"{resp.status} {resp.url}")

        page.on("response", on_response)

        # ---- 170. wizard type tiles (+ HR quick-start on the delimited tile) --------------
        login(page)
        page.goto(f"{BASE}/sources/new")
        page.wait_for_selector("text=Step 1 of 5")
        page.click('[data-testid="source-type-delimited_file"]')
        page.wait_for_selector('[data-testid="hr-quickstart"]')
        must_170 = [
            "SCIM 2.0",
            "Google Workspace",
            "Quick-start: HR feed (standard template)",
            "Web API",
        ]
        # The six tiles and the quick-start are taller than 900 px with the wizard's footer: a
        # taller viewport frames the whole step instead of cutting the footer.
        fit_viewport(page, "button:has-text('Continue')")
        scroll_into_view(page, "text=Step 1 of 5")
        assert_must_in_view(page, must_170)
        assert_inside(page, '[data-testid="source-type-google_workspace"]', "Google Workspace tile")
        assert_inside(page, '[data-testid="hr-quickstart"]', "HR quick-start")
        assert_inside(page, "button:has-text('Continue')", "wizard footer")
        shot(page, "170-wizard-type-tiles", must_170)
        restore_viewport(page)

        # ---- 171/172. SCIM connection + successful test + preview rows -------------------
        page.click('[data-testid="source-type-scim"]')
        page.get_by_role("button", name="Continue").click()
        page.wait_for_selector("text=SCIM 2.0 connection")
        page.fill("input[placeholder='Okta SCIM directory']", "IdP SCIM directory")
        field_input(page, "SCIM base URL").fill(MOCK_SCIM_BASE)
        field_input(page, "Bearer token").fill(SCIM_TOKEN)
        page.get_by_role("radio", name="User's groups[] attribute").click()
        page.wait_for_timeout(300)
        # The whole SCIM connection step (URL, auth, membership mode, filter, inactive toggle and
        # the "What the sync reads" box) is taller than 900 px: the viewport grows to fit it.
        must_171 = ["SCIM 2.0 connection", "Group membership", "RFC 7644"]
        fit_viewport(page, "p:has-text('What the sync reads') >> xpath=..")
        scroll_into_view(page, "text=SCIM 2.0 connection")
        # The membership card is the bordered box around its title, not the title alone.
        assert_inside(page, "p:has-text('Group membership') >> xpath=..", "membership card")
        assert_inside(page, "text=What the sync reads", "note box")
        assert_must_in_view(page, must_171)
        shot(page, "171-scim-connection", must_171)
        restore_viewport(page)

        page.get_by_role("button", name="Continue").click()
        page.wait_for_selector("text=Step 3 of 5")
        page.wait_for_selector("text=emails[work|primary|other].value")
        page.get_by_role("button", name="Continue").click()
        page.wait_for_selector("text=Step 4 of 5")
        page.get_by_role("button", name="Continue").click()
        page.wait_for_selector('[data-testid="review-scim"]')
        page.get_by_role("button", name="Test configuration").click()
        page.wait_for_selector('[data-testid="test-result"]', timeout=40_000)
        page.wait_for_selector("text=Connected: 64 user(s), 8 group(s)", timeout=40_000)
        page.wait_for_selector('[data-testid="connection-step-groups"]')
        page.wait_for_timeout(500)
        # The whole review step from the page header: the review summary (with the membership
        # mode), the test result and the connection steps share one frame. The frame ends where
        # the preview's *heading* begins (the preview table has its own frame, 172), so the
        # heading does not dangle at the bottom edge and the page below is cut in a gap.
        must_171b = [
            "Connected: 64 user(s), 8 group(s)",
            "users:",
            "groups:",
            "user groups attribute",
        ]
        frame_above(page, "text=Preview rows from page 1", "text=Connect a system")
        assert_inside(page, "text=Connect a system", "page header")
        assert_inside(page, '[data-testid="review-scim"]', "review summary")
        assert_inside(page, '[data-testid="connection-steps"]', "connection steps")
        assert_must_in_view(page, must_171b)
        shot(page, "171b-scim-connection-test", must_171b)
        restore_viewport(page)

        page.wait_for_selector('[data-testid="scim-preview-rows"] tr')
        rows = page.locator('[data-testid="scim-preview-rows"] tr')
        assert rows.count() >= 5, f"only {rows.count()} preview rows"
        first = rows.nth(0).inner_text()
        assert "user-001" in first and "Engineering" in first, first
        # The heading above the card is the frame's top target: its margin is the clear space
        # under the top bar, so the card's border and padding do not sit flush under the header.
        scroll_into_view(page, "text=Preview rows from page 1")
        assert_inside(page, "text=Preview rows from page 1", "preview heading")
        assert_inside(page, '[data-testid="scim-preview"]', "SCIM preview table")
        assert_table_fits(page, '[data-testid="scim-preview"] > div', "SCIM preview wrapper")
        for header in ("Native ID", "Account", "Email", "Department", "Active", "Entitlements"):
            assert_inside(
                page, f'[data-testid="scim-preview"] th:has-text("{header}")', f"{header} header"
            )
        assert_inside(page, '[data-testid="scim-preview-rows"] tr >> nth=0', "first preview row")
        # Native ids never break mid-word (the run-1 frame showed ``user-`` / ``001``): every
        # id is one line of text, and no cell in the table clips its text.
        id_lines = page.locator('[data-testid="scim-preview-rows"] td:first-child').evaluate_all(
            """(cells) => cells.map((cell) => {
              const range = document.createRange();
              range.selectNodeContents(cell);
              return range.getClientRects().length;
            })"""
        )
        assert id_lines and max(id_lines) == 1, f"a native id wraps onto a second line: {id_lines}"
        print(f"  asserted {len(id_lines)} native ids each on one line")
        clipped = page.locator('[data-testid="scim-preview-rows"] td').evaluate_all(
            """(cells) => cells
              .filter((cell) => cell.scrollWidth > cell.clientWidth + 1)
              .map((cell) => cell.textContent.trim())"""
        )
        assert not clipped, f"preview cells clip their text: {clipped}"
        # The brief asks for the same fit at 1280 px (the wizard column is max-w-3xl either way).
        page.set_viewport_size({"width": 1280, "height": 900})
        page.wait_for_timeout(300)
        assert_table_fits(
            page, '[data-testid="scim-preview"] > div', "SCIM preview wrapper at 1280"
        )
        page.set_viewport_size(VIEWPORT)
        page.wait_for_timeout(300)
        # Frame the review step from the last summary card (Correlation) down to the preview's
        # bottom border, with a taller viewport: at 900 px the Test configuration row sat 2 px
        # under the top bar and the preview heading was scrolled out of the frame.
        # (the Correlation card to the preview's bottom is 1431 px: over the cap, so the frame
        # starts at the Test configuration row and holds the whole preview card and the footer)
        frame_between(page, "text=Test configuration", "button:has-text('Create source')", pad=16)
        assert_inside(page, "button:has-text('Create source')", "wizard footer")
        assert_inside(page, '[data-testid="scim-preview"]', "preview card")
        shot(page, "172-scim-preview-rows", ["Preview rows from page 1", "user-001", "scim:group:"])
        restore_viewport(page)

        # ---- 173. Google connection (service account) --------------------------------------
        page.goto(f"{BASE}/sources/new")
        page.wait_for_selector("text=Step 1 of 5")
        page.click('[data-testid="source-type-google_workspace"]')
        page.get_by_role("button", name="Continue").click()
        page.wait_for_selector("text=Google Workspace connection")
        page.fill("input[placeholder='Corporate Workspace']", "Corporate Workspace")
        field_input(page, "Service account key file (JSON)").fill(seeded["google_secret"])
        field_input(page, "Subject email").fill(GOOGLE_SUBJECT)
        field_input(page, "Domain").fill("corp.example.com")
        page.wait_for_timeout(500)
        page.wait_for_selector("text=characters loaded")
        masked = page.locator('pre[aria-label="Service account key (hidden)"]')
        assert masked.count() == 1, "the loaded key must stay masked (write-only) until shown"
        assert "private_key" not in masked.inner_text(), "the masked key leaked the key file"
        assert page.locator('textarea[aria-label="Service account key file"]').count() == 0, (
            "the key textarea must be replaced by the masked view"
        )
        assert field_input(page, "Subject email").input_value() == GOOGLE_SUBJECT
        assert field_input(page, "Domain").input_value() == "corp.example.com"
        # The whole Google connection step (name, masked key, subject, domain, page size, the
        # three toggles and the setup box) is taller than 900 px: the viewport grows to fit it.
        must_173 = [
            "Service account key file (JSON)",
            "characters loaded",
            "Subject email",
            "Sync admin roles",
            "Setup in Google Cloud",
        ]
        fit_viewport(page, "p:has-text('Setup in Google Cloud') >> xpath=..")
        scroll_into_view(page, "text=Google Workspace connection")
        assert_inside(page, "text=Service account key file (JSON)", "service-account field")
        assert_inside(page, "text=Sync admin roles", "admin-roles toggle")
        assert_inside(page, "p:has-text('Setup in Google Cloud') >> xpath=..", "setup box")
        assert_must_in_view(page, must_173)
        shot(page, "173-google-connection", must_173)
        restore_viewport(page)
        # The wizard's Test configuration dials the real Google endpoints (the form has no
        # override fields by design), so the Google *connection* evidence lives in the API-driven
        # live smoke; here the review step shows the write-only key summary.
        page.get_by_role("button", name="Continue").click()
        page.wait_for_selector("text=Step 3 of 5")
        page.get_by_role("button", name="Continue").click()
        page.wait_for_selector("text=Step 4 of 5")
        page.get_by_role("button", name="Continue").click()
        page.wait_for_selector('[data-testid="review-google"]')
        page.wait_for_timeout(400)
        scroll_into_view(page, '[data-testid="review-google"]')
        assert_inside(page, '[data-testid="review-google"]', "Google review list")
        shot(
            page,
            "173b-google-connection-review",
            ["Key file:", "(write-only)", "users + groups + admin roles", GOOGLE_SUBJECT],
        )

        # ---- 174. HR preset mapping + profile preview ---------------------------------------
        page.goto(f"{BASE}/sources/new")
        page.wait_for_selector("text=Step 1 of 5")
        page.click('[data-testid="source-type-delimited_file"]')
        page.wait_for_selector('[data-testid="hr-quickstart-apply"]')
        page.click('[data-testid="hr-quickstart-apply"]')
        page.wait_for_selector('[data-testid="hr-quickstart-applied"]')
        page.get_by_role("button", name="Continue").click()
        page.wait_for_selector('[data-testid="hr-template-banner"]')
        page.fill("input[placeholder='Corporate HR feed']", "Corporate HR feed (walkthrough)")
        page.get_by_role("button", name="Continue").click()
        page.wait_for_selector("text=Step 3 of 5")
        page.wait_for_selector('[data-testid="hr-profile-preview"]')
        page.wait_for_timeout(400)
        must_174 = [
            "Authoritative identity profile preview",
            "Department",
            "Title",
            "Location",
            "Manager",
            "Status",
            "employment_status",
        ]
        # The profile preview sits at the top of step 3 above the pre-filled mapping table: the
        # whole step is taller than 900 px, so the viewport grows to frame both whole.
        fit_viewport(page, "button:has-text('Continue')")
        scroll_into_view(page, "text=Step 3 of 5")
        assert_must_in_view(page, must_174)
        assert_inside(page, '[data-testid="hr-profile-preview"]', "HR profile preview")
        assert_inside(page, "button:has-text('Continue')", "wizard footer")
        shot(page, "174-hr-preset-mapping", must_174)
        restore_viewport(page)

        # ---- 175/176/179. SCIM source detail -------------------------------------------------
        page.goto(f"{BASE}/sources/{seeded['scim']['id']}")
        page.wait_for_selector('[data-testid="card-scim"]')
        page.wait_for_selector('[data-testid="stat-scim-groups"]')
        page.wait_for_timeout(600)
        groups_stat = page.locator('[data-testid="stat-scim-groups"]').inner_text()
        assert "8" in groups_stat, groups_stat
        pages_stat = page.locator('[data-testid="stat-scim-pages"]').inner_text()
        assert any(ch.isdigit() for ch in pages_stat), f"pages stat shows no number: {pages_stat!r}"
        # Header, both stat rows and the SCIM service card are taller than 900 px together: the
        # viewport grows to frame the whole overview from the page top.
        fit_viewport(page, '[data-testid="card-scim"]')
        scroll_into_view(page, "h2:has-text('Phase O SCIM directory')")
        assert_inside(page, "h2:has-text('Phase O SCIM directory')", "source header")
        assert_inside(page, "[role=tablist]", "source tabs")
        assert_inside(page, '[data-testid="stat-scim-groups"]', "SCIM groups stat")
        assert_inside(page, '[data-testid="card-scim"]', "SCIM service card")
        must_175 = [
            "SCIM 2.0 service",
            "Membership",
            "bearer",
            "scim:group:",
            "Included, flagged inactive",
        ]
        assert_must_in_view(page, must_175)
        shot(page, "175-scim-detail-overview", must_175)
        restore_viewport(page)

        # ---- 175b. the Correlation tab and its explanation -------------------------------
        # The seeded SCIM source is not authoritative and has no rules, so every account is
        # uncorrelated and the card explains exactly that; the tab label carries the count.
        page.get_by_role("tab", name=re.compile(r"^Correlation")).click()
        page.wait_for_selector('[data-testid="uncorrelated-explanation"]')
        page.wait_for_timeout(500)
        explanation = page.locator('[data-testid="uncorrelated-explanation"]').inner_text()
        assert "not authoritative" in explanation and "no correlation rules" in explanation, (
            explanation
        )
        must_175b = ["Uncorrelated accounts", "This source is not authoritative", "It has no"]
        # The frame ends where the uncorrelated table begins: the explanation is the subject,
        # and the table's own scroll box (max-h-96) would otherwise cut a row at the edge.
        frame_above(
            page,
            '[data-testid="uncorrelated-explanation"] ~ *',
            "[role=tablist]",
            pad=7,  # of the card's 16 px margin: its border stays 9 px above the edge
        )
        assert_inside(page, "[role=tablist]", "source tabs")
        # the card's 16 px margin is the whole gap to the table card: 9 px of it under the border
        assert_inside(
            page, '[data-testid="uncorrelated-explanation"]', "explanation", clear_bottom=4
        )
        assert_must_in_view(page, must_175b)
        shot(page, "175b-scim-correlation-uncorrelated", must_175b)
        restore_viewport(page)
        page.get_by_role("tab", name="Overview").click()
        page.wait_for_selector('[data-testid="card-scim"]')

        page.get_by_role("tab", name="Entitlements").click()
        page.wait_for_selector("text=Privileged")
        page.wait_for_timeout(500)
        security_row = page.locator("tr", has_text="Security")
        assert security_row.count() >= 1, "the Security group row is missing"
        assert security_row.locator("text=Privileged").count() >= 1, (
            "the Security group's privileged badge is missing"
        )
        others = page.locator("tbody tr", has_not_text="Security")
        assert others.locator("text=Privileged").count() == 0, "another group is privileged"
        assert_inside(page, "tr:has-text('Security')", "Security entitlement row")
        shot(
            page,
            "176-scim-entitlements",
            ["Security", "Privileged", "Engineering", "Contractors"],
        )

        login(page)  # fresh page state for the dark-mode shot (keeps the listeners)
        page.get_by_role("button", name="Toggle theme").click()
        page.wait_for_function("document.documentElement.classList.contains('dark')")
        page.goto(f"{BASE}/sources/{seeded['scim']['id']}")
        page.wait_for_selector('[data-testid="card-scim"]')
        page.get_by_role("tab", name="Accounts").click()
        page.wait_for_selector("text=user-001")
        page.wait_for_timeout(500)
        assert_dark(page)
        # The accounts table pages 25 rows (taller than any frame): the header, the tabs and the
        # first rows are framed from the top, the last whole row ending at the bottom edge.
        must_179 = ["user-001", "ada.lovelace1@corp.example.com", "Accounts"]
        frame_rows(page, "h2:has-text('Phase O SCIM directory')", "tbody tr")
        assert_must_in_view(page, must_179)
        assert_inside(page, "h2:has-text('Phase O SCIM directory')", "source header")
        assert_inside(page, "[role=tablist]", "source tabs")
        assert_inside(page, "tbody tr >> nth=0", "first account row")
        shot(page, "179-scim-accounts-dark", must_179)
        page.get_by_role("button", name="Toggle theme").click()
        page.wait_for_function("!document.documentElement.classList.contains('dark')")

        # ---- 177. Google source detail (roles / super admins) ------------------------------
        page.goto(f"{BASE}/sources/{seeded['google']['id']}")
        page.wait_for_selector('[data-testid="card-google"]')
        page.wait_for_selector('[data-testid="stat-google-roles"]')
        page.wait_for_timeout(600)
        roles_stat = page.locator('[data-testid="stat-google-roles"]').inner_text()
        assert "3" in roles_stat, roles_stat
        privileged_stat = page.locator('[data-testid="stat-google-privileged"]').inner_text()
        assert "2" in privileged_stat and "1 super" in privileged_stat, privileged_stat
        admins = page.locator('[data-testid="google-super-admins"]').inner_text()
        assert "1" in admins, admins
        must_177 = [
            "Google Workspace",
            "Admin roles",
            "admin@corp.example.com",
            "3 role(s) after the last sync",
            "Super admins",
            "write-only",
        ]
        fit_viewport(page, '[data-testid="card-google"]')
        scroll_into_view(page, "h2:has-text('Phase O Google Workspace')")
        assert_inside(page, "h2:has-text('Phase O Google Workspace')", "source header")
        assert_inside(page, "[role=tablist]", "source tabs")
        assert_inside(page, '[data-testid="stat-google-groups"]', "Google groups stat")
        assert_inside(page, '[data-testid="card-google"]', "Google Workspace card")
        assert_must_in_view(page, must_177)
        shot(page, "177-google-detail-overview", must_177)
        restore_viewport(page)

        # ---- 178. Web API preset picker -----------------------------------------------------
        page.goto(f"{BASE}/sources/new")
        page.wait_for_selector("text=Step 1 of 5")
        page.click('[data-testid="source-type-web_api"]')
        page.wait_for_selector('[data-testid="preset-select"]')
        # ---- 42. Web API tile selected, no preset yet (the Phase D shot, whose frame
        # predates the SCIM / Google tiles and the preset picker: recaptured here, whole).
        page.wait_for_timeout(300)
        must_42 = [
            "Delimited file",
            "LDAP / Active Directory",
            "Microsoft Entra ID",
            "SCIM 2.0",
            "Google Workspace",
            "Web API",
            "Start from a preset",
            "Pre-fills the endpoint",
        ]
        fit_viewport(page, "button:has-text('Continue')")
        scroll_into_view(page, "text=Step 1 of 5")
        assert_inside(page, "button:has-text('Continue')", "wizard footer")
        assert_must_in_view(page, must_42)
        shot(page, "42-webapi-wizard-type", must_42)
        restore_viewport(page)
        page.select_option('[data-testid="preset-select"]', "workday_raas")
        page.wait_for_selector('[data-testid="preset-applied"]')
        page.wait_for_selector("text=customreport2")
        assert page.locator('[data-testid="preset-select"]').input_value() == "workday_raas"
        page.wait_for_timeout(300)
        must_178 = ["Start from a preset", "Preset", "customreport2", "Report_Entry"]
        # The six tiles, the preset picker and the wizard footer are taller than 900 px.
        fit_viewport(page, "button:has-text('Continue')")
        scroll_into_view(page, '[data-testid="preset-picker"]')
        assert_inside(page, '[data-testid="preset-picker"]', "preset picker")
        assert_inside(page, "button:has-text('Continue')", "wizard footer")
        assert_must_in_view(page, must_178)
        shot(page, "178-webapi-preset-picker", must_178)
        page.select_option('[data-testid="preset-select"]', "sap_success_factors")
        page.wait_for_selector("text=d.results")
        page.wait_for_timeout(300)
        assert page.locator('[data-testid="preset-select"]').input_value() == "sap_success_factors"
        must_178b = ["d.results", "d.__next", "Pre-fills the endpoint"]
        fit_viewport(page, "button:has-text('Continue')")
        scroll_into_view(page, '[data-testid="preset-picker"]')
        assert_inside(page, '[data-testid="preset-picker"]', "preset picker")
        assert_inside(page, "button:has-text('Continue')", "wizard footer")
        assert_must_in_view(page, must_178b)
        shot(page, "178b-webapi-preset-successfactors", must_178b)
        restore_viewport(page)
        # The option labels (Workday / SuccessFactors) are native <option>s: not "visible" to
        # Playwright and not captured open, so assert them from the DOM instead.
        option_labels = page.locator('[data-testid="preset-select"] option').all_inner_texts()
        assert "Workday RaaS (Custom Report)" in option_labels, option_labels
        assert "SAP SuccessFactors (OData v2)" in option_labels, option_labels
        print("  asserted preset options:", option_labels)

        # ---- 178c/178d. steps 2 and 3 with the preset applied -----------------------------
        # A fresh wizard: ``applyPreset`` fills the name only when it is empty, so after the
        # Workday preset above the source would still be called "Workday RaaS" with the
        # SuccessFactors config. Here the name is what the preset gives it.
        page.goto(f"{BASE}/sources/new")
        page.wait_for_selector("text=Step 1 of 5")
        page.click('[data-testid="source-type-web_api"]')
        page.wait_for_selector('[data-testid="preset-select"]')
        page.select_option('[data-testid="preset-select"]', "sap_success_factors")
        page.wait_for_selector("text=d.results")
        # The preset's values are input values and select labels, not text nodes, so they are
        # asserted from the DOM (``text=`` does not see an input's value); the MUST lists stay
        # with the visible labels and hints.
        page.get_by_role("button", name="Continue").click()
        page.wait_for_selector("text=Step 2 of 5")
        page.wait_for_timeout(500)
        # The name field is on this step: the preset named the source while the field was empty.
        assert field_input(page, "Source name").input_value() == "SAP SuccessFactors", field_input(
            page, "Source name"
        ).input_value()
        print("  asserted the preset-named source: SAP SuccessFactors")

        def input_value(label: str) -> str:
            return field_input(page, label).input_value()

        assert input_value("Base URL") == "https://apiXX.successfactors.com/odata/v2", input_value(
            "Base URL"
        )
        assert input_value("Accounts endpoint") == "/User", input_value("Accounts endpoint")
        selects = page.locator("main select")  # auth type, HTTP method, paging strategy
        assert selects.nth(0).input_value() == "basic", selects.nth(0).input_value()
        assert selects.nth(1).input_value() == "GET", selects.nth(1).input_value()
        paging = selects.nth(2)
        assert paging.input_value() == "odata_next_link", paging.input_value()
        assert paging.evaluate("el => el.selectedOptions[0].textContent") == "OData next link"
        assert input_value("Page size") == "200", input_value("Page size")
        print(
            "  asserted the preset's step-2 values: base URL, /User, basic auth,"
            " OData next link, 200 per page"
        )
        must_178c = ["Base URL", "Authentication", "Pagination", "d.__next", "Page size"]
        fit_viewport(page, "button:has-text('Continue')")
        scroll_into_view(page, "text=Step 2 of 5")
        assert_must_in_view(page, must_178c)
        assert_inside(page, "button:has-text('Continue')", "wizard footer")
        shot(page, "178c-webapi-preset-applied", must_178c)
        restore_viewport(page)
        # Step 2 needs a secret before Continue unlocks (the preset never fills one in).
        page.locator("input[type=password]").fill("dummy-secret")
        page.get_by_role("button", name="Continue").click()
        page.wait_for_selector("text=Step 3 of 5")
        page.wait_for_timeout(500)
        assert field_input(page, "Record path").input_value() == "d.results", field_input(
            page, "Record path"
        ).input_value()
        assert field_input(page, "Native ID").input_value() == "userId", field_input(
            page, "Native ID"
        ).input_value()
        assert field_input(page, "Account name").input_value() == "username"
        assert field_input(page, "Email").input_value() == "email"
        assert field_input(page, "Manager").input_value() == "manager/hr/managerId"
        print("  asserted the preset's field map: d.results, userId, username, email, manager")
        # The whole step (13 field rows + entitlements) is taller than the 1400 px cap, so
        # the frame ends where the Title / Location row begins: the grid gap above it is the
        # whitespace at the bottom edge, and the first four rows of the map are shown whole.
        must_178d = ["Record path", "Field map", "Native ID", "Manager", "Department"]
        frame_above(page, 'label:has-text("Title")', "text=Step 3 of 5")
        assert_must_in_view(page, must_178d)
        assert_inside(page, 'label:has-text("Department")', "Department field")
        shot(page, "178d-webapi-preset-field-map", must_178d)
        restore_viewport(page)
        browser.close()

    if console_errors:
        print("\nConsole errors:")
        for line in console_errors:
            print(f"  {line}")
    if api_failures:
        print("\nFailed API responses:")
        for line in api_failures:
            print(f"  {line}")
    assert not console_errors and not api_failures, "console errors or failed API responses"
    print(f"\nAll Phase O screenshots saved to {OUT}.")


if __name__ == "__main__":
    main()
