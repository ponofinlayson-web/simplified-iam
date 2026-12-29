#!/usr/bin/env python3
"""Phase K UI walkthrough + screenshots (150–159) with Playwright + system Chromium.

Seeds the email-rules scenario through the API (a delimited-file source with a reviewer, a
subject, an owner and a technician; a campaign; a scoped rule; branding), then captures the
Email settings modal's new tabs and four rendered emails:

    150-templates-tab          Message templates: the expanded placeholder catalogue
    151-template-preview       the live preview resolving role variables ("not set")
    152-rules-list             Notification rules: the list + "most-specific wins" note
    153-rule-editor            the rule editor (scope + recipients + override + preview)
    154-branding-tab           Branding: signature / logo / colour + the live preview
    155-policy-row             a policy row with Digest + "Repeat only while pending > N"
    156-campaign-mail          a campaign reminder with the entitlements table + role names
    157-digest-mail            a digest listing two campaigns (open_campaign_count = 2)
    158-request-mail           an access-request mail with requester / approver names
    159-remediation-mail       a remediation mail with technician / owner + branding

Run from the host against a running stack: ``python3 scripts/phase_k_screenshots.py
http://localhost:8096`` (pass the base URL as argv[1] — it is read at import time). It never
overwrites 130–139 (Phase J) and never rotates the admin password (admin/admin must work).

Requires Playwright + system Chromium (see the other phase_*_screenshots.py scripts).
"""

from __future__ import annotations

import http.cookiejar
import json
import os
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
DOMAIN = "k-shots.example.com"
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


def upload_csv(source_id: int, csv_body: str) -> int:
    boundary = "----siaphasek"
    body = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="file"; filename="k-shots.csv"\r\n'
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
        return resp.status


def identity_by_email(email: str):
    status, body = api("GET", "/api/identities?limit=200")
    for row in (body or {}).get("items", []) if status == 200 else []:
        if row.get("email") == email:
            return row
    return None


def delivered_html(reference_type: str, subject_part: str) -> str:
    """The most recent delivered mail for a reference type whose subject matches."""
    status, body = api("GET", "/api/email/messages?limit=100")
    items = (body or {}).get("items", []) if status == 200 else []
    for item in sorted(items, key=lambda r: r.get("created_at", ""), reverse=True):
        if item.get("status") != "sent":
            continue
        if item.get("reference_type") != reference_type:
            continue
        if subject_part and subject_part not in (item.get("subject") or ""):
            continue
        status, detail = api("GET", f"/api/email/messages/{item['id']}")
        if status == 200 and detail.get("body_html"):
            return detail["body_html"]
    return ""


def seed() -> dict:
    status, _ = api("POST", "/api/auth/login", {"username": "admin", "password": ADMIN_PASSWORD})
    assert status == 200, "admin/admin login failed (this script never rotates it)"
    # Clean slate for the rules/branding/templates we are about to exercise.
    api("POST", "/api/notifications/templates/reset")
    api("POST", "/api/notifications/policies/reset")
    status, rules = api("GET", "/api/notifications/rules")
    for row in (rules or {}).get("items", []) if isinstance(rules, dict) else []:
        api("DELETE", f"/api/notifications/rules/{row['id']}")
    api("PUT", "/api/notifications/branding", {})

    payload = {
        "name": f"Phase K shots {os.getpid()}",
        "source_type": "delimited_file",
        "is_authoritative": True,
        "connector_config": {
            "delimiter": ",",
            "has_header": True,
            "multi_value_sep": ";",
            "columns": ["id", "name", "email", "groups"],
            "mapping": {
                "native_id": "id",
                "account_name": "name",
                "display_name": "name",
                "email": "email",
                "entitlements": ["groups"],
            },
        },
        "correlation_config": [{"account_attr": "email", "identity_attr": "email"}],
    }
    status, source = api("POST", "/api/sources", payload)
    assert status in (200, 201), f"source create: {status}"
    csv_body = (
        "id,name,email,groups\n"
        f"1,Alice Reviewer,reviewer@{DOMAIN},reviewers\n"
        f"2,Bob Subject,bob@{DOMAIN},Admin Portal;Finance App\n"
        f"3,Carol Owner,owner@{DOMAIN},\n"
        f"4,Dan Technician,tech@{DOMAIN},\n"
    )
    assert upload_csv(source["id"], csv_body) == 202, "source upload failed"

    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and identity_by_email(f"bob@{DOMAIN}") is None:
        time.sleep(0.5)
    owner = identity_by_email(f"owner@{DOMAIN}")
    technician = identity_by_email(f"tech@{DOMAIN}")
    reviewer = identity_by_email(f"reviewer@{DOMAIN}")
    assert owner and technician and reviewer, "seeded identities missing"
    status, source = api(
        "PUT",
        f"/api/sources/{source['id']}",
        {"owner_identity_id": owner["id"], "technician_identity_id": technician["id"]},
    )
    assert status == 200, f"source owner/tech: {status}"

    # Branding (applied to every mail below).
    api(
        "PUT",
        "/api/notifications/branding",
        {"brand_color": "#0f766e", "signature": "The Simplified-IAM Team"},
    )

    # Campaign reminder template with role + structured variables.
    api(
        "PUT",
        "/api/notifications/templates/certification_review_pending",
        {
            "subject": "Review {campaign_name} — {pending_count} left for {reviewer_name}",
            "intro_text": (
                "Hello {recipient_name},\n\n"
                "Manager: {manager_name}\n"
                "Owner: {source_owner_name} · Technician: {technician_name}\n"
                "{entitlements_table}\n"
                "Progress: {decided_count}/{total_count} ({completion_percent}%)."
            ),
        },
    )

    return {"source": source, "reviewer": reviewer, "owner": owner, "technician": technician}


def make_campaign(reviewer_id: int, source_id: int, name: str) -> dict:
    status, campaign = api(
        "POST",
        "/api/campaigns",
        {
            "name": name,
            "reviewer_identity_id": reviewer_id,
            "scope": {"all_sources": False, "source_ids": [source_id]},
        },
    )
    assert status in (200, 201), f"campaign create: {status}"
    api("POST", f"/api/campaigns/{campaign['id']}/generate")
    status, started = api("POST", f"/api/campaigns/{campaign['id']}/start")
    assert status == 200, f"campaign start: {status}"
    return started


def pump() -> None:
    api("POST", "/api/notifications/scan")
    api("POST", "/api/email/pump")

    time.sleep(0.4)
    api("POST", "/api/email/pump")


def shot(page: Page, name: str) -> None:
    page.wait_for_timeout(700)
    page.screenshot(path=str(OUT / f"{name}.png"), full_page=False, animations="disabled")
    print(f"  saved {name}.png")


def assert_whole(page: Page, selector: str, label: str) -> None:
    box = page.locator(selector).first.bounding_box()
    assert box, f"{label}: {selector} not visible"
    h = page.viewport_size["height"]
    assert box["y"] >= -0.5 and box["y"] + box["height"] <= h + 0.5, (
        f"{label}: cut ({box['y']:.0f}–{box['y'] + box['height']:.0f} vs {h})"
    )
    print(f"  {label} whole: y {box['y']:.0f}–{box['y'] + box['height']:.0f}")


def use_viewport(page: Page, viewport: dict) -> None:
    """Resize the window (the modal body is max-h-[70vh], so a taller viewport grows it)."""
    page.set_viewport_size(viewport)
    page.wait_for_timeout(350)


def login(page: Page, username: str, password: str) -> None:
    page.request.post(f"{BASE}/api/auth/logout")
    page.goto(f"{BASE}/login")
    page.wait_for_selector("input[autocomplete=username]")
    page.fill("input[autocomplete=username]", username)
    page.fill("input[autocomplete=current-password]", password)
    page.keyboard.press("Enter")
    page.wait_for_timeout(2200)
    assert "/login" not in page.url and "/change-password" not in page.url, (
        f"login as {username} failed (url={page.url}); admin/admin must remain"
    )


def open_email_modal(page: Page, tab: str) -> None:
    page.goto(f"{BASE}/settings")
    page.wait_for_selector('[data-testid="email-status"]', timeout=20_000)
    page.locator('[data-testid="email-configure"]').click()
    page.wait_for_selector('[role="dialog"]', timeout=20_000)
    page.get_by_role("tab", name=tab).click()
    page.wait_for_timeout(500)


def set_content(page: Page, html: str) -> None:
    page.set_content(html)
    page.wait_for_timeout(400)


def main() -> None:
    seeded = seed()
    print("seeded source + identities + branding")

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROMIUM, args=["--no-sandbox"])
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
        page = ctx.new_page()
        page.set_default_timeout(25_000)

        login(page, "admin", ADMIN_PASSWORD)

        # --- 150. templates tab: expanded placeholder catalogue ------------------------------
        open_email_modal(page, "Message templates")
        page.wait_for_selector('[data-testid="template-placeholders"]', timeout=20_000)
        chips = page.locator('[data-testid="template-placeholders"] > [data-testid]')
        assert chips.count() >= 31, f"expected >= 31 placeholder chips, got {chips.count()}"
        assert_whole(page, '[data-testid="template-placeholders"]', "placeholder catalogue")
        shot(page, "150-templates-tab")

        # --- 151. template editor live preview (role variables -> "not set") -----------------
        subject = page.locator('[data-testid="template-subject-certification_review_pending"]')
        subject.click()
        page.wait_for_selector('[data-testid="template-live-preview"]', timeout=20_000)
        preview_text = page.locator('[data-testid="template-live-preview"]').inner_text()
        assert "not set" in preview_text, (
            "live preview should show 'not set' for a missing role name"
        )
        # The live preview (subject + plain text + HTML) is taller than the 900 px modal body;
        # grow the viewport (phase_h TALL_VIEWPORT) so the whole card fits in one frame.
        use_viewport(page, {"width": 1440, "height": 1300})
        assert_whole(page, '[data-testid="template-live-preview"]', "live preview")
        shot(page, "151-template-preview")
        page.get_by_role("button", name="Close").click()
        page.wait_for_selector('[role="dialog"]', state="detached")

        # --- 152. rules list ------------------------------------------------------------------
        # Seed one rule so the list is not empty.
        status, rule = api(
            "POST",
            "/api/notifications/rules",
            {
                "name": "Engineering reminders",
                "event_key": "certification_review_pending",
                "scope_kind": "source",
                "source_id": seeded["source"]["id"],
                "extra_recipients": [{"type": "role", "role": "administrator"}],
            },
        )
        assert status in (200, 201), f"rule create: {status}"
        open_email_modal(page, "Notification rules")
        page.wait_for_selector('[data-testid="notification-rules-panel"]', timeout=20_000)
        assert_whole(page, '[data-testid="notification-rules-panel"]', "rules panel")
        shot(page, "152-rules-list")

        # --- 153. rule editor -----------------------------------------------------------------
        page.locator('[data-testid="rule-new"]').click()
        page.wait_for_selector('[data-testid="rule-editor-new"]', timeout=20_000)
        assert_whole(page, '[data-testid="rule-editor-new"]', "rule editor")
        shot(page, "153-rule-editor")
        page.locator('[data-testid="rule-editor-new"]').locator("button", has_text="Cancel").click()
        page.get_by_role("button", name="Close").click()
        page.wait_for_selector('[role="dialog"]', state="detached")

        # --- 154. branding tab ----------------------------------------------------------------
        open_email_modal(page, "Branding")
        page.wait_for_selector('[data-testid="branding-panel"]', timeout=20_000)
        assert_whole(page, '[data-testid="branding-panel"]', "branding panel")
        shot(page, "154-branding-tab")
        page.get_by_role("button", name="Close").click()
        page.wait_for_selector('[role="dialog"]', state="detached")

        # --- 155. policy row with digest + repeat-while-pending --------------------------------
        open_email_modal(page, "Reminders & escalation")
        page.wait_for_selector(
            '[data-testid="policy-row-certification_review_pending"]', timeout=20_000
        )
        assert_whole(page, '[data-testid="policy-row-certification_review_pending"]', "policy row")
        shot(page, "155-policy-row")
        page.get_by_role("button", name="Close").click()
        page.wait_for_selector('[role="dialog"]', state="detached")
        # The email shots below render whole HTML documents; return to the standard viewport.
        use_viewport(page, {"width": 1440, "height": 900})

        # --- 156–159. rendered emails ---------------------------------------------------------
        campaign = make_campaign(
            seeded["reviewer"]["id"], seeded["source"]["id"], f"K shots campaign {os.getpid()}"
        )
        pump()
        html = delivered_html("campaign", "Review K shots campaign")
        assert html, "campaign reminder email not found in the delivery log"
        set_content(page, html)
        shot(page, "156-campaign-mail")

        # Close the reminder campaign so the digest below counts only its own two campaigns.
        api("POST", f"/api/campaigns/{campaign['id']}/cancel")

        # Digest over two campaigns.
        api(
            "PUT",
            "/api/notifications/policies/certification_review_pending",
            {
                "enabled": True,
                "repeat_every": 1,
                "repeat_unit": "minutes",
                "max_repeats": None,
                "escalate_after_repeats": None,
                "digest": True,
                "repeat_while_pending_gt": 0,
                "subject": "Digest: {open_campaign_count} campaigns need review",
                "intro_text": "You have {pending_count} open campaigns.",
            },
        )
        make_campaign(seeded["reviewer"]["id"], seeded["source"]["id"], f"K digest A {os.getpid()}")
        digest_campaign = make_campaign(
            seeded["reviewer"]["id"], seeded["source"]["id"], f"K digest B {os.getpid()}"
        )
        pump()
        digest_html = delivered_html("digest", "2 campaigns need review")
        assert digest_html, "digest email not found in the delivery log"
        set_content(page, digest_html)
        shot(page, "157-digest-mail")

        # Access-request mail: link a login to Bob, request on his behalf through the API.
        bob = identity_by_email(f"bob@{DOMAIN}")
        status, _ = api(
            "POST",
            "/api/users",
            {
                "username": "k_bob",
                "password": "Shots-Pass-123!",
                "email": f"bob@{DOMAIN}",
                "role": "reviewer",
                "identity_id": bob["id"],
            },
        )
        assert status in (200, 201), f"bob user create: {status}"
        status, entitlements = api(
            "GET", f"/api/entitlements?source_id={seeded['source']['id']}&limit=200"
        )
        ents = entitlements.get("items", []) if isinstance(entitlements, dict) else []
        assert ents, "no entitlements seeded"
        # Bob already holds "Admin Portal" / "Finance App"; request "reviewers" (Alice's group)
        # so the request is a real ask, not an "already holds every entitlement" 409.
        reviewers_ent = next((e for e in ents if e.get("name") == "reviewers"), None)
        assert reviewers_ent, "reviewers entitlement missing"
        profile_payload = {
            "name": "K Reviewers",
            "source_id": seeded["source"]["id"],
            "entitlement_ids": [reviewers_ent["id"]],
            "requestable": True,
            "approval_route": ["source_owner"],
        }
        status, profile = api("POST", "/api/access-profiles", profile_payload)
        assert status in (200, 201), f"profile create: {status}"
        api("POST", "/api/auth/logout", {})
        api("POST", "/api/auth/login", {"username": "k_bob", "password": "Shots-Pass-123!"})
        status, _ = api(
            "POST",
            "/api/requests",
            {"access_profile_id": profile["id"], "identity_id": bob["id"]},
        )
        assert status in (200, 201), f"request create: {status}"
        api("POST", "/api/auth/logout", {})
        api("POST", "/api/auth/login", {"username": "admin", "password": ADMIN_PASSWORD})
        # Reset the digest policy so the scan doesn't also emit digests.
        api("POST", "/api/notifications/policies/reset")
        api("POST", "/api/notifications/templates/reset")
        api(
            "PUT",
            "/api/notifications/templates/access_request_approval_pending",
            {
                "subject": "Approve {item_name} for {identity_name}",
                "intro_text": (
                    "Hello {recipient_name},\n\n{requester_name} requested {item_name} for "
                    "{identity_name}.\nApprovers: {approver_names}"
                ),
            },
        )
        pump()
        request_html = delivered_html("access_request", "Approve K Reviewers")
        assert request_html, "access-request mail not found in the delivery log"
        set_content(page, request_html)
        shot(page, "158-request-mail")

        # Remediation mail: revoke one item of a still-active digest campaign so a task opens
        # for the technician (the reminder campaign above was cancelled, so its items are closed).
        status, items = api("GET", f"/api/campaigns/{digest_campaign['id']}/items?decision=pending")
        pending = items.get("items", []) if isinstance(items, dict) else []
        assert pending, "no pending campaign items"
        status, _ = api(
            "POST",
            f"/api/campaigns/{digest_campaign['id']}/items/{pending[0]['id']}/decide",
            {"decision": "revoked", "comment": "remove access"},
        )
        assert status == 200, f"decide revoke: {status}"
        api(
            "PUT",
            "/api/notifications/templates/remediation_open",
            {
                "subject": "Remove {item_name} from {identity_name}",
                "intro_text": (
                    "Hello {recipient_name},\n\nTechnician: {technician_name}\n"
                    "Source owner: {source_owner_name}\n\nRemove {item_name} for {identity_name}."
                ),
            },
        )
        pump()
        remediation_html = delivered_html("remediation_task", "Remove ")
        assert remediation_html, "remediation mail not found in the delivery log"
        set_content(page, remediation_html)
        shot(page, "159-remediation-mail")

        browser.close()

    print("\n150–159 captured.")


if __name__ == "__main__":
    main()
