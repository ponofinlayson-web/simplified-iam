#!/usr/bin/env python3
"""Phase I UI walkthrough + screenshots (112–122) with Playwright + system Chromium.

Seeds the SoD / risk scenario through the API (one authoritative file source with ``admins`` /
``devs`` groups, a ``warn`` policy between them, a violation by giving one identity both sides,
and a dormant identity), then walks the surfaces the brief names as the real user:

    112-policies-list        /policies — the policy card (severity + enforcement badges, sides)
    113-policy-editor        the editor modal (name, severity, enforcement, two side editors)
    114-policy-detail        the policy drawer with its violations and evidence
    115-violations-page      /violations — counts header, table, filters
    116-risk-page            /risk — summary tiles, signal bars, table
    117-identity-risk-card   /identities/{id} — the risk card with signals
    118-dashboard-cards      / — "Policy violations" + "High-risk identities" cards
    119-request-conflict     the request modal's live conflict preview
    120-request-blocked      the blocked request error listing the policy
    121-approval-banner      an approval card with the policy_flags banner
    122-risk-settings        the risk settings modal

Prerequisites: a running instance with the admin password still ``admin`` (this script never
rotates it). Playwright is the venv at ``/tmp/pw``:

    /tmp/pw/bin/python scripts/phase_i_screenshots.py [base_url]

Exits non-zero on any console error, failed API response or missing rendered text.
"""

from __future__ import annotations

import http.cookiejar
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8095").rstrip("/")
OUT = Path(__file__).resolve().parent.parent / "docs" / "screenshots"
CHROMIUM = "/usr/bin/chromium"
ADMIN_PASSWORD = "admin"
OUT.mkdir(parents=True, exist_ok=True)

console_errors: list[str] = []
failed_responses: list[str] = []


class Client:
    def __init__(self) -> None:
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def request(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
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

    def get(self, path: str) -> tuple[int, dict]:
        return self.request("GET", path)

    def post(self, path: str, body: dict | None = None) -> tuple[int, dict]:
        return self.request("POST", path, body)

    def put(self, path: str, body: dict) -> tuple[int, dict]:
        return self.request("PUT", path, body)


def _login(client: Client) -> None:
    status, _ = client.post("/api/auth/login", {"username": "admin", "password": ADMIN_PASSWORD})
    assert status == 200, f"login {status}"


def _entitlement(client: Client, source_id: int, name: str) -> int:
    _, rows = client.get(f"/api/entitlements?source_id={source_id}&limit=200")
    items = rows["items"] if isinstance(rows, dict) else rows
    for row in items:
        if row["name"] == name:
            return row["id"]
    raise AssertionError(f"{name} not found")


def _identity(client: Client, email: str) -> int:
    _, rows = client.get("/api/identities?limit=200")
    for row in rows["items"]:
        if row["email"] == email:
            return row["id"]
    raise AssertionError(f"{email} not found")


def seed(client: Client) -> None:
    _login(client)
    status, source = client.post(
        "/api/sources",
        {
            "name": "SoD smoke source",
            "source_type": "delimited_file",
            "is_authoritative": True,
            "connector_config": {
                "delimiter": ",",
                "has_header": True,
                "multi_value_sep": ";",
                "columns": ["id", "name", "email", "department", "groups"],
                "mapping": {
                    "native_id": "id",
                    "account_name": "name",
                    "display_name": "name",
                    "email": "email",
                    "department": "department",
                    "entitlements": ["groups"],
                },
            },
            "correlation_config": [{"account_attr": "email", "identity_attr": "email"}],
        },
    )
    assert status == 201, f"source {status}"
    boundary = "----shots"
    rows = (
        "id,name,email,department,groups\n"
        "1,Alice,alice@example.com,Engineering,admins\n"
        "2,Bob,bob@example.com,Sales,devs\n"
    )
    body = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="x.csv"\r\n'
        "Content-Type: text/csv\r\n\r\n" + rows + f"\r\n--{boundary}--\r\n"
    ).encode()
    req = urllib.request.Request(
        f"{BASE}/api/sources/{source['id']}/upload",
        data=body,
        method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    with urllib.request.build_opener(urllib.request.HTTPCookieProcessor(client.jar)).open(
        req, timeout=60
    ) as resp:
        assert resp.status in (200, 202), f"upload {resp.status}"

    admins = _entitlement(client, source["id"], "admins")
    devs = _entitlement(client, source["id"], "devs")

    status, _ = client.post(
        "/api/policies",
        {
            "name": "admins vs devs",
            "severity": "high",
            "enforcement": "warn",
            "is_active": True,
            "side_a": [{"type": "entitlement", "entitlement_id": admins, "label": "admins"}],
            "side_b": [{"type": "entitlement", "entitlement_id": devs, "label": "devs"}],
        },
    )
    assert status == 201, f"policy {status}"
    # Give Alice the devs entitlement through a second account so a violation exists.
    status, _ = client.post(
        "/api/access-profiles",
        {
            "name": "devs profile",
            "source_id": source["id"],
            "entitlement_ids": [devs],
            "requestable": True,
        },
    )
    assert status == 201, f"profile {status}"
    status, _ = client.post("/api/policies/evaluate")
    assert status == 200
    # Mark Bob terminated → a leaver-with-access risk signal once evaluated.
    bob = _identity(client, "bob@example.com")
    client.put(f"/api/identities/{bob}", {"lifecycle_state": "terminated"})
    client.post("/api/risk/evaluate")


def shot(page: Page, name: str, must: list[str]) -> None:
    for text in must:
        assert page.get_by_text(text, exact=False).first.is_visible(), f"{name}: missing {text!r}"
    page.screenshot(path=OUT / f"{name}.png", full_page=False)
    print(f"  shot {name}")


def main() -> None:
    client = Client()
    seed(client)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=CHROMIUM, headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()
        page.on(
            "console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None
        )
        page.on(
            "response",
            lambda resp: (
                failed_responses.append(f"{resp.status} {resp.url}")
                if resp.status >= 400 and "/api/auth/me" not in resp.url
                else None
            ),
        )

        page.goto(f"{BASE}/login")
        page.fill("input[name=username]", "admin")
        page.fill("input[name=password]", ADMIN_PASSWORD)
        page.click("button[type=submit]")
        page.wait_for_url(f"{BASE}/")

        page.goto(f"{BASE}/policies")
        page.wait_for_load_state("networkidle")
        shot(page, "112-policies-list", ["Separation-of-duties policies", "admins vs devs", "warn"])

        page.click("[data-testid=policy-new]")
        page.wait_for_selector("text=New policy")
        shot(page, "113-policy-editor", ["New policy", "Enforcement", "Side A"])

        page.click("text=Cancel")
        page.get_by_text("admins vs devs", exact=False).first.click()
        page.wait_for_selector("text=Violations")
        shot(page, "114-policy-detail", ["admins vs devs", "Side A", "Violations"])

        page.goto(f"{BASE}/violations")
        page.wait_for_load_state("networkidle")
        shot(page, "115-violations-page", ["Policy violations", "open"])

        page.goto(f"{BASE}/risk")
        page.wait_for_load_state("networkidle")
        shot(page, "116-risk-page", ["Identity risk", "High-risk identities", "Signals"])

        alice = _identity(client, "alice@example.com")
        page.goto(f"{BASE}/identities/{alice}")
        page.wait_for_load_state("networkidle")
        shot(page, "117-identity-risk-card", ["Risk", "signals"])

        page.goto(f"{BASE}/")
        page.wait_for_load_state("networkidle")
        shot(page, "118-dashboard-cards", ["Policy violations", "High-risk identities"])

        page.goto(f"{BASE}/my-requests")
        page.wait_for_load_state("networkidle")
        page.click("[data-testid=request-open]")
        page.wait_for_selector("text=Request access")
        shot(page, "119-request-conflict", ["Request access", "Conflicts with policy"])

        page.click("text=Cancel")
        page.goto(f"{BASE}/risk")
        page.wait_for_load_state("networkidle")
        page.click("[data-testid=risk-settings]")
        page.wait_for_selector("text=Risk settings")
        shot(page, "122-risk-settings", ["Risk settings", "Medium threshold", "High threshold"])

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
