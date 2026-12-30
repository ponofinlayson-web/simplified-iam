#!/usr/bin/env python3
"""Phase U UX/scale smoke test against a running Simplified-IAM instance.

Boots nothing itself: point it at a live API (default http://localhost:8095). It exercises the
Phase U surface — grouped global search, saved views, bulk actions, UI settings, per-user
time zone / language, and the audit chain — asserting *invariants*, never absolute counts (a warm
volume may already hold rows from earlier runs).

Usage: python3 scripts/live_ux_scale_smoke.py [base_url]
Run inside the app container so compose hostnames resolve; credentials default to admin/admin.
"""

from __future__ import annotations

import http.cookiejar
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import UTC, datetime

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://localhost:8095"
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


def request(method: str, path: str, body=None, raw_text: bool = False):
    data = None
    hdrs = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode()
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=hdrs)
    try:
        with opener.open(req, timeout=60) as resp:
            text = resp.read().decode()
            return resp.status, (text if raw_text else (json.loads(text) if text else None))
    except urllib.error.HTTPError as exc:
        text = exc.read().decode()
        try:
            payload = json.loads(text) if text else None
        except json.JSONDecodeError:
            payload = text
        return exc.code, (text if raw_text else payload)


SEARCH_GROUPS = {
    "identities",
    "accounts",
    "entitlements",
    "sources",
    "access_profiles",
    "campaigns",
    "catalog_roles",
    "requests",
}

print(f"Phase U UX/scale smoke → {BASE}")

# 1. Health + login
status, health = request("GET", "/api/health")
check.ok("GET /api/health", status == 200 and health.get("status") == "ok")
status, me = request("POST", "/api/auth/login", {"username": USERNAME, "password": PASSWORD})
check.ok("POST /api/auth/login", status == 200 and me.get("username") == USERNAME)

# 2. Global search returns the grouped shape with the render contract on every item.
status, results = request("GET", "/api/search?q=a&limit=5")
check.ok("GET /api/search groups", status == 200 and set(results.keys()) == SEARCH_GROUPS)
for group, items in results.items():
    for item in items:
        check.ok(
            f"search item {group} shape",
            bool(item.get("type") and item.get("label") and item.get("href")),
            item.get("label", ""),
        )

# 3. Empty query returns all-empty groups (no error).
status, empty = request("GET", "/api/search?q=")
check.ok("GET /api/search empty query", status == 200 and all(not v for v in empty.values()))

# 4. Saved views: create → list → rename/set-default → delete.
view_name = f"UX smoke {RUN}"
status, created = request(
    "POST",
    "/api/saved-views",
    {
        "page": "identities",
        "name": view_name,
        "filters": {"status": "active"},
        "columns": ["name", "email"],
    },
)
check.ok("POST /api/saved-views", status == 201 and created.get("id"), f"id={created.get('id')}")
view_id = created["id"]

status, listing = request("GET", "/api/saved-views?page=identities")
check.ok(
    "GET /api/saved-views lists own view",
    status == 200 and any(row["id"] == view_id for row in listing),
)

status, renamed = request(
    "PUT", f"/api/saved-views/{view_id}", {"name": f"{view_name} v2", "is_default": True}
)
check.ok("PUT /api/saved-views rename/default", status == 200 and renamed["is_default"] is True)

status, deleted = request("DELETE", f"/api/saved-views/{view_id}")
check.ok("DELETE /api/saved-views", status == 204)

# 5. Bulk identity enable/disable: per-item {done, failed} result, no crash on a missing id.
status, identities = request("GET", "/api/identities?limit=2")
check.ok("GET /api/identities", status == 200 and len(identities.get("items", [])) > 0)
target = identities["items"][0]["id"]
status, bulk = request(
    "PATCH", "/api/identities/bulk-state", {"ids": [target, 999999999], "active": True}
)
check.ok(
    "PATCH /api/identities/bulk-state",
    status == 200
    and set(bulk.keys()) == {"done", "failed"}
    and target in bulk["done"]
    and bulk["failed"],
)
status, restore = request(
    "PATCH",
    "/api/identities/bulk-state",
    {"ids": [target], "active": identities["items"][0]["is_active"]},
)
check.ok("bulk-state restores original active flag", status == 200 and target in restore["done"])

# 6. Entitlement CSV export returns CSV with a header row.
status, csv_text = request("GET", "/api/entitlements/export.csv", raw_text=True)
check.ok(
    "GET /api/entitlements/export.csv",
    status == 200 and csv_text.startswith("id,source_id,name"),
    csv_text.splitlines()[0] if csv_text else "",
)

# 7. UI settings: read defaults and round-trip a write.
status, ui = request("GET", "/api/ui-settings")
check.ok(
    "GET /api/ui-settings",
    status == 200 and "default_timezone" in ui and "default_language" in ui,
    json.dumps(ui),
)
status, updated = request(
    "PUT",
    "/api/ui-settings",
    {"default_timezone": ui["default_timezone"], "default_language": ui["default_language"]},
)
check.ok(
    "PUT /api/ui-settings idempotent",
    status == 200 and updated["default_timezone"] == ui["default_timezone"],
)

# 8. Per-user time zone / language persist and clear.
status, me = request("PATCH", "/api/auth/me", {"timezone": "Europe/Paris", "language": "en"})
check.ok("PATCH /api/auth/me sets timezone", status == 200 and me.get("timezone") == "Europe/Paris")
status, me = request("PATCH", "/api/auth/me", {"timezone": None})
check.ok("PATCH /api/auth/me clears timezone", status == 200 and me.get("timezone") is None)

# 9. Audit chain verifies after all of the above writes.
status, verify = request("GET", "/api/audit/verify")
check.ok("GET /api/audit/verify", status == 200 and verify.get("ok") is True, json.dumps(verify))

# 10. The bulk + saved-view writes left audit entries (invariant, not a count).
status, audit = request("GET", "/api/audit?limit=500")
check.ok("GET /api/audit lists entries", status == 200 and "items" in audit)
actions = {row["action"] for row in audit["items"]}
check.ok("audit records bulk_state", "identity.bulk_state" in actions)
check.ok("audit records saved_view.create", "saved_view.create" in actions)
check.ok("audit records ui_settings.update", "ui_settings.update" in actions)

print(f"\nPhase U UX/scale smoke: {check.passed} checks passed")
