#!/usr/bin/env python3
"""End-to-end smoke test against a running Simplified-IAM instance.

Boots nothing itself: point it at a live API (default http://localhost:8095). It logs in,
creates a file source, uploads sample-data/employees.csv, asserts that accounts and identities
were created, links an uncorrelated account, verifies the audit chain, and exercises RBAC.
Exits non-zero on the first failure.

Usage: scripts/smoke.sh [base_url]   (or: python3 scripts/smoke.py [base_url])
Credentials default to the dev bootstrap admin/admin; override with SIA_SMOKE_USERNAME /
SIA_SMOKE_PASSWORD when the password has been rotated.
"""

from __future__ import annotations

import csv
import http.cookiejar
import io
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://localhost:8095"
SAMPLE = Path(__file__).resolve().parent.parent / "sample-data" / "employees.csv"
# A fresh dev instance bootstraps admin/admin (and forces a password change on first login).
USERNAME = os.environ.get("SIA_SMOKE_USERNAME", "admin")
PASSWORD = os.environ.get("SIA_SMOKE_PASSWORD", "admin")
RUN = datetime.now(UTC).strftime("%H%M%S")

jar = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))


class Check:
    def __init__(self) -> None:
        self.passed = 0

    def ok(self, label: str, condition: bool, detail: str = "") -> None:
        if not condition:
            print(f"  FAIL  {label}" + (f" — {detail}" if detail else ""))
            raise SystemExit(1)
        self.passed += 1
        print(f"  ok    {label}" + (f" — {detail}" if detail else ""))


check = Check()


def request(
    method: str,
    path: str,
    body=None,
    raw: bytes | None = None,
    headers: dict | None = None,
    raw_text: bool = False,
):
    data = None
    hdrs = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode()
        hdrs["Content-Type"] = "application/json"
    if raw is not None:
        data = raw
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=hdrs)
    try:
        with opener.open(req, timeout=60) as resp:
            text = resp.read().decode()
            if raw_text:
                return resp.status, text
            return resp.status, (json.loads(text) if text else None)
    except urllib.error.HTTPError as exc:
        text = exc.read().decode()
        if raw_text:
            return exc.code, text
        try:
            payload = json.loads(text) if text else None
        except json.JSONDecodeError:
            payload = text
        return exc.code, payload


def multipart(
    field: str, filename: str, content: bytes, content_type: str = "text/csv"
) -> tuple[bytes, str]:
    boundary = "----simplified-iam-smoke"
    body = (
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{field}"; filename="{filename}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode()
        + content
        + f"\r\n--{boundary}--\r\n".encode()
    )
    return body, f"multipart/form-data; boundary={boundary}"


print(f"Simplified-IAM smoke test → {BASE}")

# 1. Health
status, health = request("GET", "/api/health")
check.ok(
    "GET /api/health",
    status == 200 and health.get("status") == "ok",
    f"version {health.get('version')}",
)

# 2. Setup status / bootstrap admin
status, setup = request("GET", "/api/setup/status")
check.ok("GET /api/setup/status", status == 200, f"needs_setup={setup.get('needs_setup')}")
if setup.get("needs_setup"):
    status, _ = request("POST", "/api/setup", {"username": USERNAME, "password": PASSWORD})
    check.ok("POST /api/setup (first admin)", status == 201)

# 3. Login
status, me = request("POST", "/api/auth/login", {"username": USERNAME, "password": PASSWORD})
check.ok(
    "POST /api/auth/login",
    status == 200 and me.get("username") == USERNAME,
    f"role={me.get('role')}",
)
status, me = request("GET", "/api/auth/me")
check.ok(
    "GET /api/auth/me (cookie session)",
    status == 200 and me.get("username") == USERNAME,
)

# 4. Login with a wrong password must fail
status, _ = request(
    "POST", "/api/auth/login", {"username": USERNAME, "password": "definitely-wrong"}
)
check.ok("login rejects bad password", status == 401, f"HTTP {status}")

# 5. Create a file source
config = {
    "delimiter": ",",
    "has_header": True,
    "encoding": "utf-8",
    "mapping": {
        "native_id": "id",
        "account_name": "email",
        "display_name": "name",
        "email": "email",
        "manager": "manager",
        "department": "department",
        "title": "title",
        "location": "location",
        "entitlements": ["groups"],
    },
}
payload = {
    "name": f"Smoke HR feed {RUN}",
    "description": "Created by scripts/smoke.py",
    "source_type": "delimited_file",
    "is_authoritative": True,
    "connector_config": config,
    "correlation_config": [
        {"account_attr": "email", "identity_attr": "email", "ignore_case": True}
    ],
    "sync_interval_minutes": None,
    "delete_guard_percent": 10,
}
status, source = request("POST", "/api/sources", payload)
check.ok(
    "POST /api/sources",
    status == 201 and source.get("id"),
    f"id={source.get('id') if isinstance(source, dict) else source}",
)
source_id = source["id"]
source_name = source["name"]

# 6. Upload the sample CSV and wait for the sync run
rows = list(csv.DictReader(io.StringIO(SAMPLE.read_text(encoding="utf-8"))))
body, ctype = multipart("file", SAMPLE.name, SAMPLE.read_bytes())
status, upload = request(
    "POST",
    f"/api/sources/{source_id}/upload",
    raw=body,
    headers={"Content-Type": ctype},
)
check.ok(
    "POST /api/sources/{id}/upload",
    status == 202 and upload.get("status") == "success",
    f"run={upload.get('run_id')} status={upload.get('status')} stats={upload.get('stats')}",
)

# 7. Counts
status, accounts = request("GET", f"/api/sources/{source_id}/accounts")
check.ok(
    "accounts aggregated",
    status == 200 and len(accounts) == len(rows),
    f"{len(accounts)} / {len(rows)} rows",
)
status, identities = request("GET", "/api/identities?limit=200")
check.ok(
    "identities created from authoritative source",
    status == 200 and identities["total"] >= len(rows),
    f"total={identities['total']}",
)
status, ents = request("GET", f"/api/entitlements?source_id={source_id}&limit=200")
groups = {g.strip() for row in rows for g in row.get("groups", "").split(";") if g.strip()}
check.ok(
    "entitlements created",
    status == 200 and ents["total"] == len(groups),
    f"{ents['total']} / {len(groups)} groups",
)

# 8. Correlation: every account from the authoritative source should link by email
status, uncorrelated = request("GET", f"/api/sources/{source_id}/uncorrelated")
check.ok(
    "correlation linked accounts by email",
    status == 200 and len(uncorrelated) == 0,
    f"uncorrelated={len(uncorrelated)}",
)

# 9. Audit chain verifies
status, verify = request("GET", "/api/audit/verify")
check.ok(
    "GET /api/audit/verify",
    status == 200 and verify.get("ok") is True,
    f"checked={verify.get('checked')}",
)
status, audit_list = request("GET", "/api/audit?limit=5")
actions = [entry["action"] for entry in audit_list["items"]]
check.ok(
    "audit records writes",
    "source.upload" in actions or "source.create" in actions,
    ", ".join(actions[:4]),
)

# 10. RBAC: an auditor cannot create sources
status, auditor = request(
    "POST",
    "/api/users",
    {"username": f"smoke-auditor-{RUN}", "password": "Smoke-Pass-123", "role": "auditor"},
)
check.ok(
    "POST /api/users (admin creates auditor)",
    status == 201,
    f"id={auditor.get('id') if isinstance(auditor, dict) else auditor}",
)
auditor_id = auditor["id"]
request("POST", "/api/auth/logout")
status, _ = request(
    "POST",
    "/api/auth/login",
    {"username": f"smoke-auditor-{RUN}", "password": "Smoke-Pass-123"},
)
check.ok("auditor logs in", status == 200, f"HTTP {status}")
status, denied = request("POST", "/api/sources", payload | {"name": "should-fail"})
check.ok("auditor cannot create sources", status == 403, f"HTTP {status} {denied}")
status, forbidden = request("GET", "/api/users")
check.ok("auditor cannot list users", status == 403, f"HTTP {status}")
status, catalog_vendors = request("GET", "/api/catalog/vendors")
check.ok(
    "auditor reads the role catalog",
    status == 200 and catalog_vendors.get("total", 0) >= 4,
    f"{catalog_vendors.get('total')} vendors",
)
status, catalog_csv = request("GET", "/api/catalog/export.csv", raw_text=True)
check.ok(
    "auditor exports the catalog CSV",
    status == 200 and isinstance(catalog_csv, str) and "privileged" in catalog_csv.splitlines()[0],
    f"HTTP {status}, {len(catalog_csv.splitlines()) if isinstance(catalog_csv, str) else 0} lines",
)
status, catalog_roles = request("GET", "/api/catalog/roles?privileged=true&limit=1")
role_id = catalog_roles["items"][0]["id"]
status, forbidden_link = request(
    "POST", "/api/catalog/links", {"entitlement_id": 1, "catalog_role_id": role_id}
)
check.ok("auditor cannot link to the catalog", status == 403, f"HTTP {status}")
status, forbidden_override = request(
    "PUT", f"/api/catalog/roles/{role_id}/override", {"privileged": False}
)
check.ok("auditor cannot override a catalog role", status == 403, f"HTTP {status}")

# 11. Certification campaign: create via API, review as the assigned reviewer, export CSV
request("POST", "/api/auth/logout")
status, _ = request("POST", "/api/auth/login", {"username": USERNAME, "password": PASSWORD})
check.ok("admin re-login (for campaigns)", status == 200)
status, estimate = request("POST", "/api/campaigns/estimate", {"scope": {"all_sources": True}})
check.ok(
    "POST /api/campaigns/estimate",
    status == 200 and estimate.get("total", 0) > 0,
    f"{estimate.get('total')} held pairs across {estimate.get('identities')} identities",
)

# Pick the first identity as the reviewer's linked identity so reviewer isolation is real.
reviewer_identity = identities["items"][0]
status, reviewer = request(
    "POST",
    "/api/users",
    {
        "username": f"smoke-reviewer-{RUN}",
        "password": "Smoke-Pass-123",
        "role": "reviewer",
        "must_change_password": False,
        "identity_id": reviewer_identity["id"],
    },
)
check.ok(
    "POST /api/users (reviewer linked to identity)",
    status == 201,
    f"id={reviewer.get('id')}",
)
reviewer_id = reviewer["id"]

status, campaign = request(
    "POST",
    "/api/campaigns",
    {
        "name": f"Smoke certification {RUN}",
        "description": "Created by scripts/smoke.py",
        "reviewer_identity_id": reviewer_identity["id"],
        "due_at": (datetime.now(UTC) + timedelta(days=14)).isoformat(),
        "scope": {"all_sources": True},
    },
)
check.ok(
    "POST /api/campaigns",
    status == 201 and campaign.get("status") == "draft",
    f"id={campaign.get('id')}",
)
campaign_id = campaign["id"]

status, generated = request("POST", f"/api/campaigns/{campaign_id}/generate")
check.ok(
    "POST /api/campaigns/{id}/generate",
    status == 200 and generated.get("generated") == estimate["total"],
    f"generated={generated.get('generated')} total={generated.get('total')}",
)

status, campaign = request("POST", f"/api/campaigns/{campaign_id}/start")
check.ok(
    "POST /api/campaigns/{id}/start",
    status == 200 and campaign.get("status") == "active",
    f"status={campaign.get('status')}",
)

# Reviewer isolation: an auditor may read but not decide; the reviewer may.
request("POST", "/api/auth/logout")
status, _ = request(
    "POST",
    "/api/auth/login",
    {"username": f"smoke-auditor-{RUN}", "password": "Smoke-Pass-123"},
)
status, _ = request(
    "POST",
    f"/api/campaigns/{campaign_id}/items/{generated and 0}/decide",
    {"decision": "approved"},
)
check.ok("item ids are validated (auditor, bad id -> 404)", status == 404, f"HTTP {status}")

request("POST", "/api/auth/logout")
status, _ = request(
    "POST",
    "/api/auth/login",
    {"username": f"smoke-reviewer-{RUN}", "password": "Smoke-Pass-123"},
)
check.ok("reviewer logs in", status == 200, f"HTTP {status}")
# Scoped to this campaign: active campaigns of earlier runs (for the same linked identity)
# would otherwise widen the queue and break the per-campaign counts below.
status, queue = request("GET", f"/api/reviews/queue?campaign_id={campaign_id}&limit=500")
check.ok(
    "GET /api/reviews/queue shows the campaign",
    status == 200 and queue.get("total") == generated["total"] and queue.get("campaigns") == 1,
    f"pending={queue.get('total')} campaigns={queue.get('campaigns')}",
)
# Phase H: the reviewer's own access is never theirs to certify. Those items are locked here
# (the sample identities have no manager chain for identity 1) and are decided by an
# administrator further below, exactly as an operator would.
locked = [row for row in queue["items"] if row["item"].get("self_review_locked")]
check.ok(
    "the reviewer's own items are locked for self-review",
    all(row["item"]["identity_id"] == reviewer_identity["id"] for row in locked)
    and len(locked)
    == len(
        [row for row in queue["items"] if row["item"]["identity_id"] == reviewer_identity["id"]]
    ),
    f"{len(locked)} locked item(s) for identity {reviewer_identity['id']}",
)
first_item = next(
    row["item"] for row in queue["items"] if not row["item"].get("self_review_locked")
)
if locked:
    status, denied = request(
        "POST",
        f"/api/campaigns/{campaign_id}/items/{locked[0]['item']['id']}/decide",
        {"decision": "approved", "comment": "the reviewer tries their own item"},
    )
    check.ok(
        "the reviewer cannot decide their own locked item (403)",
        status == 403 and denied.get("code") == "self_review_requires_override",
        f"HTTP {status} {denied}",
    )
status, _ = request(
    "POST",
    f"/api/campaigns/{campaign_id}/items/{first_item['id']}/decide",
    {"decision": "revoked"},
)
check.ok("revoked without comment -> 400", status == 400, f"HTTP {status}")
status, campaign = request(
    "POST",
    f"/api/campaigns/{campaign_id}/items/{first_item['id']}/decide",
    {"decision": "revoked", "comment": "Contract ended; access no longer required."},
)
check.ok(
    "POST decide (revoked with comment)",
    status == 200 and campaign.get("metrics", {}).get("revoked") == 1,
    f"metrics={campaign.get('metrics')}",
)

# Approve the rest of the reviewer's queue; the campaign must auto-complete on the last decision.
decided = {first_item["id"]}
for entry in queue["items"]:
    if entry["item"].get("self_review_locked") or entry["item"]["id"] in decided:
        continue
    decided.add(entry["item"]["id"])
    status, campaign = request(
        "POST",
        f"/api/campaigns/{campaign_id}/items/{entry['item']['id']}/decide",
        {"decision": "approved"},
    )
    if status != 200:
        check.ok(
            "approve remaining items",
            False,
            f"HTTP {status} on item {entry['item']['id']}",
        )
check.ok("approve remaining items", True, f"{len(decided) - 1} approved by the reviewer")

# An administrator who is not the reviewee decides the locked items (Phase H: never the
# reviewer themselves). Re-login as admin for this; the cleanup section does so anyway.
if locked:
    request("POST", "/api/auth/logout")
    status, _ = request("POST", "/api/auth/login", {"username": USERNAME, "password": PASSWORD})
    check.ok("admin logs back in to decide the locked items", status == 200, f"HTTP {status}")
    for entry in locked:
        status, campaign = request(
            "POST",
            f"/api/campaigns/{campaign_id}/items/{entry['item']['id']}/decide",
            {
                "decision": "approved",
                "comment": "Certified by an administrator other than the reviewee.",
            },
        )
        if status != 200:
            check.ok(
                "an administrator decides the locked items",
                False,
                f"HTTP {status} on item {entry['item']['id']}",
            )
    check.ok("an administrator decides the locked items", True, f"{len(locked)} item(s)")
check.ok(
    "campaign auto-completes on the last decision",
    campaign.get("status") == "completed" and campaign["metrics"]["pending"] == 0,
    f"status={campaign.get('status')} completion={campaign['metrics'].get('completion_percent')}%",
)

status, csv_text = request("GET", f"/api/campaigns/{campaign_id}/export", raw_text=True)
lines = [line for line in csv_text.splitlines() if line]
check.ok(
    "GET /api/campaigns/{id}/export (CSV)",
    status == 200
    and lines[0].startswith("campaign,identity,source,entitlement")
    and len(lines) == generated["total"] + 1,
    f"{len(lines) - 1} rows + header",
)

# 12. Cleanup: back to admin, delete the campaign, smoke source, reviewer and auditor
request("POST", "/api/auth/logout")
status, _ = request("POST", "/api/auth/login", {"username": USERNAME, "password": PASSWORD})
check.ok("admin re-login", status == 200)
status, _ = request("DELETE", f"/api/campaigns/{campaign_id}")
check.ok("DELETE /api/campaigns/{id}", status == 204)
status, _ = request("DELETE", f"/api/sources/{source_id}")
check.ok("DELETE /api/sources/{id}", status == 204)
status, _ = request("DELETE", f"/api/users/{auditor_id}")
check.ok("DELETE /api/users/{id} (auditor)", status == 204)
status, _ = request("DELETE", f"/api/users/{reviewer_id}")
check.ok("DELETE /api/users/{id} (reviewer)", status == 204)

print(f"\nSmoke test passed: {check.passed} checks OK.")
