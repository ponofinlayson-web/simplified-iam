#!/usr/bin/env python3
"""Phase I UI walkthrough + screenshots (112-122) with Playwright + system Chromium.

Seeds the SoD / risk scenario through the API, then walks the surfaces the brief names
as the real user. The seed now actually creates a violation (Alice holds both ``admins``
and ``devs`` through two accounts) and links the bootstrap admin to Bob so the request
modal has a recipient.

Prerequisites: a running instance with the admin password still ``admin`` (this script never
rotates it), Playwright in the venv at ``/tmp/pw`` and Chromium at ``/usr/bin/chromium``.
Run from inside the canvas container against the host stack:

    /tmp/pw/bin/python scripts/phase_i_screenshots.py http://host.docker.internal:8095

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

# Expected network failures during the walkthrough: the pre-login /api/auth/me poll
# (401) and the deliberate SoD block on shot 120 (409). Anything else is a real error.
_EXPECTED_CONSOLE_SUBSTRINGS = ("401 (Unauthorized)", "409 (Conflict)")


def _is_expected_console_error(text: str) -> bool:
    return any(needle in text for needle in _EXPECTED_CONSOLE_SUBSTRINGS)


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


def _login(client: Client) -> dict:
    status, user = client.post("/api/auth/login", {"username": "admin", "password": ADMIN_PASSWORD})
    assert status == 200, f"login {status}"
    return user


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


def _upload(client: Client, source_id: int, rows: str) -> None:
    boundary = "----shots"
    body = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="x.csv"\r\n'
        "Content-Type: text/csv\r\n\r\n" + rows + f"\r\n--{boundary}--\r\n"
    ).encode()
    req = urllib.request.Request(
        f"{BASE}/api/sources/{source_id}/upload",
        data=body,
        method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    with urllib.request.build_opener(urllib.request.HTTPCookieProcessor(client.jar)).open(
        req, timeout=60
    ) as resp:
        assert resp.status in (200, 202), f"upload {resp.status}"


def seed(client: Client) -> tuple[int, int]:
    """Seed the scenario and return (alice_id, policy_id)."""
    user = _login(client)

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
    # Alice holds admins (row 1) AND devs (row 4) through two accounts -> a violation.
    # Bob and Carol hold devs only; Bob is the admin's linked identity for the request shots.
    _upload(
        client,
        source["id"],
        "id,name,email,department,groups\n"
        "1,Alice,alice@example.com,Engineering,admins\n"
        "2,Bob,bob@example.com,Sales,devs\n"
        "3,Carol,carol@example.com,Sales,devs\n"
        "4,Alice Dev,alice@example.com,Engineering,devs\n",
    )
    admins = _entitlement(client, source["id"], "admins")
    devs = _entitlement(client, source["id"], "devs")

    status, policy = client.post(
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

    status, _ = client.post(
        "/api/access-profiles",
        {
            "name": "admins bundle",
            "source_id": source["id"],
            "entitlement_ids": [admins],
            "requestable": True,
        },
    )
    assert status == 201, f"admins bundle profile {status}"
    status, _ = client.post(
        "/api/access-profiles",
        {
            "name": "devs profile",
            "source_id": source["id"],
            "entitlement_ids": [devs],
            "requestable": True,
        },
    )
    assert status == 201, f"devs profile {status}"

    status, _ = client.post("/api/policies/evaluate")
    assert status == 200, f"evaluate {status}"

    # Link the bootstrap admin to Bob so the request modal has a recipient ("Me").
    bob = _identity(client, "bob@example.com")
    status, _ = client.put(f"/api/users/{user['id']}", {"identity_id": bob})
    assert status == 200, f"link admin {status}"

    # Terminate Alice -> a leaver-with-access risk signal (her accounts stay active, so the
    # violation stays open too).
    alice = _identity(client, "alice@example.com")
    status, _ = client.put(f"/api/identities/{alice}", {"lifecycle_state": "terminated"})
    assert status == 200, f"terminate alice {status}"
    status, _ = client.post("/api/risk/evaluate")
    assert status == 200, f"risk evaluate {status}"

    return alice, policy["id"]


def shot(page: Page, name: str, must: list[str]) -> None:
    for text in must:
        assert page.get_by_text(text, exact=False).first.is_visible(), f"{name}: missing {text!r}"
    page.screenshot(path=OUT / f"{name}.png", full_page=False)
    print(f"  shot {name}")


def _browser_login(page: Page) -> None:
    page.goto(f"{BASE}/login")
    page.wait_for_selector("input[autocomplete=username]")
    page.fill("input[autocomplete=username]", "admin")
    page.fill("input[autocomplete=current-password]", ADMIN_PASSWORD)
    page.keyboard.press("Enter")
    page.wait_for_timeout(2200)
    assert "/login" not in page.url and "/change-password" not in page.url, (
        f"login failed: {page.url}"
    )


def _open_request_modal(page: Page) -> None:
    page.goto(f"{BASE}/my-requests")
    page.wait_for_load_state("networkidle")
    page.click("[data-testid=new-request]")
    page.wait_for_selector("text=Request access")


def main() -> None:
    client = Client()
    alice, policy_id = seed(client)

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

        page.goto(f"{BASE}/policies")
        page.wait_for_load_state("networkidle")
        shot(page, "112-policies-list", ["Separation-of-duties policies", "admins vs devs", "warn"])

        page.click("[data-testid=policy-new]")
        page.wait_for_selector("text=New policy")
        shot(page, "113-policy-editor", ["New policy", "Enforcement", "Side A"])

        page.get_by_text("Cancel", exact=True).first.click()
        page.get_by_text("admins vs devs", exact=False).first.click()
        page.wait_for_selector("text=Violations")
        shot(page, "114-policy-detail", ["admins vs devs", "Side A", "Violations"])

        page.goto(f"{BASE}/violations")
        page.wait_for_load_state("networkidle")
        shot(page, "115-violations-page", ["Policy violations", "open"])

        page.goto(f"{BASE}/risk")
        page.wait_for_load_state("networkidle")
        shot(page, "116-risk-page", ["Identity risk", "High-risk identities", "Signals"])

        page.goto(f"{BASE}/identities/{alice}")
        page.wait_for_load_state("networkidle")
        shot(page, "117-identity-risk-card", ["Risk", "signals"])

        page.goto(f"{BASE}/")
        page.wait_for_load_state("networkidle")
        shot(page, "118-dashboard-cards", ["Policy violations", "High-risk identities"])

        # 119: live conflict preview (warn).
        _open_request_modal(page)
        page.get_by_text("admins bundle", exact=False).first.click()
        page.wait_for_selector("[data-testid=request-policy-conflicts]")
        shot(page, "119-request-conflict", ["Request access", "Conflicts with policy"])

        # 120: switch the policy to block; submitting the same request is refused.
        client.put(f"/api/policies/{policy_id}", {"enforcement": "block"})
        page.click("[data-testid=request-submit]")
        page.wait_for_selector("[data-testid=request-error]")
        shot(
            page,
            "120-request-blocked",
            ["Request access", "Blocked by separation-of-duties policy"],
        )

        # 121: back to warn; submit on behalf of Carol -> a pending approval with the banner.
        client.put(f"/api/policies/{policy_id}", {"enforcement": "warn"})
        page.click("[data-testid=request-for-someone]")
        page.fill("[data-testid=request-recipient-input]", "carol")
        page.get_by_text("carol@example.com", exact=False).first.click()
        page.wait_for_selector("[data-testid=request-policy-conflicts]")
        page.click("[data-testid=request-submit]")
        page.wait_for_url(f"{BASE}/my-requests/*")
        page.goto(f"{BASE}/approvals")
        page.wait_for_load_state("networkidle")
        page.wait_for_selector("[data-testid=approval-policy-banner]")
        shot(page, "121-approval-banner", ["Conflicts with policy", "the decision stays allowed"])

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
