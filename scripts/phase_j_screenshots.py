#!/usr/bin/env python3
"""Phase J UI walkthrough + screenshots (130-139) with Playwright + system Chromium.

Seeds one fixed-reviewer template (run once), one manager template and one near-future one-shot
template through the API, plus a scheduled report and a report run, then walks the new surfaces:
campaign templates (list, editor, run drawer), reports (schedules, built-ins, run history), the
Settings scheduler card, the dashboard "Upcoming reviews" card, and the auditor read-only views.

Prerequisites: a running instance with the admin password still ``admin`` (this script never
rotates it), Playwright in the venv at ``/tmp/pw`` and Chromium at ``/usr/bin/chromium``.
Run from inside the canvas container against the sandbox stack:

    /tmp/pw/bin/python scripts/phase_j_screenshots.py http://host.docker.internal:8098

Exits non-zero on any console error, failed API response or missing rendered text.
"""

from __future__ import annotations

import http.cookiejar
import json
import sys
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8098").rstrip("/")
OUT = Path(__file__).resolve().parent.parent / "docs" / "screenshots"
CHROMIUM = "/usr/bin/chromium"
ADMIN_PASSWORD = "admin"
OUT.mkdir(parents=True, exist_ok=True)

console_errors: list[str] = []
failed_responses: list[str] = []

# Expected network failures during the walkthrough: the pre-login /api/auth/me poll (401).
_EXPECTED_CONSOLE_SUBSTRINGS = ("401 (Unauthorized)",)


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


def _login(client: Client, username: str = "admin", password: str = ADMIN_PASSWORD) -> dict:
    status, user = client.post("/api/auth/login", {"username": username, "password": password})
    assert status == 200, f"login {status}"
    return user


def _identity(client: Client, email: str) -> int:
    _, rows = client.get("/api/identities?limit=200")
    for row in rows["items"]:
        if row.get("email") == email or row.get("username") == email:
            return row["id"]
    raise AssertionError(f"{email} not found")


def _upload(client: Client, source_id: int) -> None:
    sample = Path(__file__).resolve().parent.parent / "sample-data" / "employees.csv"
    boundary = "----shots"
    body = (
        (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="file"; filename="employees.csv"\r\n'
            "Content-Type: text/csv\r\n\r\n"
        ).encode()
        + sample.read_bytes()
        + f"\r\n--{boundary}--\r\n".encode()
    )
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


def _iso(dt: datetime) -> str:
    """Naive-UTC ISO string, matching the app's SQLite datetime convention."""
    return dt.astimezone(UTC).replace(tzinfo=None).isoformat()


def seed(client: Client) -> tuple[str, str]:
    """Seed the scenario and return the two template names (fixed + manager)."""
    _login(client)

    status, source = client.post(
        "/api/sources",
        {
            "name": "Phase J screenshots source",
            "source_type": "delimited_file",
            "is_authoritative": True,
            "connector_config": {
                "delimiter": ",",
                "has_header": True,
                "encoding": "utf-8",
                "mapping": {
                    "native_id": "id",
                    "account_name": "email",
                    "display_name": "name",
                    "email": "email",
                    "manager": "manager",
                    "entitlements": ["groups"],
                },
            },
            "correlation_config": [{"account_attr": "email", "identity_attr": "email"}],
        },
    )
    assert status == 201, f"source {status}"
    _upload(client, source["id"])

    alice = _identity(client, "alice@example.com")
    karen = _identity(client, "karen@example.com")

    fixed_name = "Quarterly review"
    status, template = client.post(
        "/api/campaign-templates",
        {
            "name": fixed_name,
            "description": "Fixed reviewer, monthly recurrence",
            "scope": {"all_sources": True},
            "reviewer_mode": "fixed",
            "reviewer_identity_id": alice,
            "due_in_days": 14,
            "on_due": "auto_approve",
            "recurrence": "monthly",
            "recurrence_day": 1,
            "start_enabled": True,
            "is_active": True,
        },
    )
    assert status == 201, f"fixed template {status}"
    status, _ = client.post(f"/api/campaign-templates/{template['id']}/run")
    assert status == 200, f"fixed run {status}"

    manager_name = "Manager review"
    status, _ = client.post(
        "/api/campaign-templates",
        {
            "name": manager_name,
            "description": "Each manager reviews their own team",
            "scope": {"all_sources": True},
            "reviewer_mode": "manager",
            "fallback_reviewer_identity_id": karen,
            "due_in_days": 7,
            "on_due": "none",
            "recurrence": "none",
            "start_enabled": True,
            "is_active": True,
        },
    )
    assert status == 201, f"manager template {status}"

    # A near-future one-shot so the dashboard "Upcoming reviews" card has content.
    status, _ = client.post(
        "/api/campaign-templates",
        {
            "name": "Q1 access review",
            "description": "One-off, starts in two days",
            "scope": {"all_sources": True},
            "reviewer_mode": "fixed",
            "reviewer_identity_id": alice,
            "due_in_days": 14,
            "on_due": "none",
            "recurrence": "none",
            "start_enabled": True,
            "is_active": True,
            "next_run_at": _iso(datetime.now(UTC) + timedelta(days=2)),
        },
    )
    assert status == 201, f"one-shot template {status}"

    status, schedule = client.post(
        "/api/reports/schedules",
        {
            "report_key": "access_review_status",
            "name": "Weekly access review",
            "cadence": "daily",
            "time_of_day": "08:00",
            "recipient_user_ids": [],
            "extra_recipients": ["admin@example.com"],
            "is_active": True,
        },
    )
    assert status == 201, f"schedule {status}"
    status, _ = client.post(f"/api/reports/schedules/{schedule['id']}/run")
    assert status == 200, f"schedule run {status}"
    status, _ = client.post("/api/reports/sync_health_30d/export")
    assert status == 200, f"export {status}"

    status, _ = client.post(
        "/api/users",
        {
            "username": "phase-j-auditor",
            "password": "Auditor-Pass-123",
            "role": "auditor",
            "must_change_password": False,
        },
    )
    assert status == 201, f"auditor user {status}"

    return fixed_name, manager_name


def shot(page: Page, name: str, must: list[str]) -> None:
    for text in must:
        assert page.get_by_text(text, exact=False).first.is_visible(), f"{name}: missing {text!r}"
    page.screenshot(path=OUT / f"{name}.png", full_page=False)
    print(f"  shot {name}")


def assert_absent(page: Page, name: str, text: str) -> None:
    page.wait_for_timeout(300)
    assert page.get_by_text(text, exact=False).count() == 0, f"{name}: {text!r} should be absent"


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


def main() -> None:
    client = Client()
    fixed_name, manager_name = seed(client)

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

        # 130: campaign templates list (fixed + manager + one-shot).
        page.goto(f"{BASE}/campaign-templates")
        page.wait_for_load_state("networkidle")
        shot(
            page,
            "130-campaign-templates",
            ["Campaign templates", fixed_name, manager_name, "Monthly"],
        )

        # 131: new template modal.
        page.get_by_text("New template", exact=True).first.click()
        page.wait_for_selector("text=Define who reviews what")
        shot(
            page,
            "131-template-editor",
            [
                "New template",
                "Reviewer",
                "Reviewer identity",
                "Recurrence",
                "On due date",
                "Start campaigns immediately",
            ],
        )
        page.get_by_text("Cancel", exact=True).first.click()

        # 132: template runs drawer.
        page.get_by_text(fixed_name, exact=False).first.click()
        page.wait_for_selector(f"text=Runs · {fixed_name}")
        page.wait_for_selector("text=completed")
        page.wait_for_timeout(500)  # let the 0.25s slide-in finish before shooting
        shot(page, "132-template-runs", [f"Runs · {fixed_name}", "Run now", "completed"])
        page.keyboard.press("Escape")
        page.wait_for_timeout(400)

        # 133: reports page (schedules + built-ins + run history).
        page.goto(f"{BASE}/reports")
        page.wait_for_load_state("networkidle")
        shot(
            page,
            "133-reports",
            [
                "Reports",
                "Scheduled reports",
                "Weekly access review",
                "Built-in reports",
                "Run history",
            ],
        )

        # 134: new schedule modal.
        page.get_by_text("New schedule", exact=True).first.click()
        page.wait_for_selector("text=Deliver a report to one or more recipients")
        shot(
            page,
            "134-schedule-editor",
            ["New schedule", "Report", "Cadence", "Time of day", "Recipients"],
        )
        page.get_by_text("Cancel", exact=True).first.click()
        page.wait_for_timeout(400)

        # 135: settings scheduler card.
        page.goto(f"{BASE}/settings")
        page.wait_for_load_state("networkidle")
        page.wait_for_selector("[data-testid=scheduler-status]")
        page.get_by_test_id("scheduler-status").scroll_into_view_if_needed()
        page.wait_for_timeout(300)
        shot(page, "135-scheduler", ["Scheduler", "Tick interval", "sync_due", "email_pump"])

        # 136: dashboard "Upcoming reviews" card.
        page.goto(f"{BASE}/")
        page.wait_for_load_state("networkidle")
        page.get_by_text("Upcoming reviews", exact=True).first.scroll_into_view_if_needed()
        page.wait_for_timeout(300)
        shot(page, "136-dashboard-upcoming-reviews", ["Upcoming reviews", "Q1 access review"])

        # 137: reports run history with a CSV download link.
        page.goto(f"{BASE}/reports")
        page.wait_for_load_state("networkidle")
        page.get_by_text("Run history", exact=False).first.scroll_into_view_if_needed()
        page.wait_for_selector("text=CSV")
        shot(page, "137-report-runs", ["Run history", "CSV"])

        # 138-139: auditor read-only views.
        context.clear_cookies()
        _browser_login(page, username="phase-j-auditor", password="Auditor-Pass-123")

        page.goto(f"{BASE}/campaign-templates")
        page.wait_for_load_state("networkidle")
        shot(page, "138-auditor-templates", ["Campaign templates", fixed_name])
        assert_absent(page, "138-auditor-templates", "New template")

        page.goto(f"{BASE}/reports")
        page.wait_for_load_state("networkidle")
        shot(page, "139-auditor-reports", ["Reports", "Built-in reports", "Run history"])
        assert_absent(page, "139-auditor-reports", "New schedule")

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
