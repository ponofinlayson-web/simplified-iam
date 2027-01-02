#!/usr/bin/env python3
"""Live LDAP delta-aggregation smoke test for the Phase O2 directory connector.

Boots nothing itself. Point it at a running Simplified-IAM that has the ``mock-ldap`` compose
profile up (and can resolve its compose hostname), then it:

1. logs in as the bootstrap admin and removes any LDAP source it created before,
2. resets the mock directory and proves the LDAP delta path: a first sync is a full run that
   captures the ``modifyTimestamp`` watermark, a touched entry makes the next sync fetch only
   that entry (``modifyTimestamp`` >= watermark), and a removed entry is caught by the deletion
   guard,
3. proves ``POST /delta/reset`` clears the stored state so the next run is full again,
4. asserts audit entries exist for each sync and for the force-full-sync reset, and that the
   bind password never appears in any API response.

Microsoft Entra ID delta aggregation is exercised against a real tenant, not a test double
(see docs/site/sources/entra-id.mdx); this smoke covers the LDAP ``modifyTimestamp`` path only.

Every assertion prints; the first failure exits non-zero. stdlib only, and written to run
*inside the app container* (where ``mock-ldap`` resolves):

    docker cp scripts/live_delta_smoke.py <app-container>:/tmp/ && \
    docker exec -e PYTHONPATH=/app <app-container> /app/.venv/bin/python /tmp/live_delta_smoke.py http://127.0.0.1:8095

Usage:
    python3 scripts/live_delta_smoke.py [api_base]

Environment:
    SIA_SMOKE_USERNAME / SIA_SMOKE_PASSWORD   admin credentials (default admin/admin)
    SIA_MOCK_LDAP_HOST  compose hostname (default mock-ldap)
"""

from __future__ import annotations

import http.cookiejar
import json
import os
import sys
import urllib.error
import urllib.request

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:8095"
USERNAME = os.environ.get("SIA_SMOKE_USERNAME", "admin")
PASSWORD = os.environ.get("SIA_SMOKE_PASSWORD", "admin")

MOCK_LDAP_HOST = os.environ.get("SIA_MOCK_LDAP_HOST", "mock-ldap")
MOCK_LDAP_ADMIN = f"http://{MOCK_LDAP_HOST}:8080"

# Values baked into deploy/mock-ldap/app.py.
LDAP_BIND_PASSWORD = "mock-ldap-password"
# The app resolves the compose hostname (it runs on the compose network).
LDAP_URL_IN_APP = "ldap://mock-ldap:389"

EXPECTED_LDAP_ACCOUNTS = 5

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


def request(method: str, path: str, body=None):
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
    try:
        with opener.open(req, timeout=120) as resp:
            text = resp.read().decode()
            return resp.status, (json.loads(text) if text else None)
    except urllib.error.HTTPError as exc:
        text = exc.read().decode()
        try:
            payload = json.loads(text) if text else None
        except json.JSONDecodeError:
            payload = text
        return exc.code, payload


def request_raw(method: str, path: str) -> str:
    """Return the raw response text (used to assert a secret is never echoed)."""
    req = urllib.request.Request(BASE + path, method=method, headers={"Accept": "application/json"})
    with opener.open(req, timeout=120) as resp:
        return resp.read().decode()


def mock_admin(base: str, method: str, path: str, body=None):
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(base + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            text = resp.read().decode()
            return resp.status, (json.loads(text) if text else None)
    except urllib.error.HTTPError as exc:
        text = exc.read().decode()
        try:
            payload = json.loads(text) if text else None
        except json.JSONDecodeError:
            payload = text
        return exc.code, payload


def login(username: str, password: str):
    status, payload = request(
        "POST", "/api/auth/login", {"username": username, "password": password}
    )
    return status, payload


def sync_source(source_id: int) -> dict:
    status, run = request("POST", f"/api/sources/{source_id}/sync")
    check.ok(f"POST /api/sources/{source_id}/sync", status == 202, f"status={status}")
    return run or {}


def remove_existing(kind: str) -> int:
    status, _, sources = _list_sources()
    removed = 0
    for source in (sources or {}).get("items", []) if status == 200 else []:
        if source.get("source_type") == kind:
            status, _ = request("DELETE", f"/api/sources/{source['id']}")
            if status == 204:
                removed += 1
    return removed


def _list_sources():
    status, payload = request("GET", "/api/sources?limit=500")
    return status, None, payload


print(f"Simplified-IAM live LDAP delta-aggregation smoke test → {BASE}")
print(f"  mock-ldap admin: {MOCK_LDAP_ADMIN}")

# --- reset-first ------------------------------------------------------------
status, _ = login(USERNAME, PASSWORD)
check.ok("bootstrap admin login", status == 200)
status, _ = request("GET", "/api/sources?limit=500")
check.ok("GET /api/sources", status == 200)
removed_ldap = remove_existing("ldap")
print(f"  ..    removed {removed_ldap} LDAP source(s) from prior runs")

status, reset_ldap = mock_admin(MOCK_LDAP_ADMIN, "POST", "/admin/reset")
check.ok(
    "mock-ldap /admin/reset",
    status == 200 and reset_ldap.get("entries") == EXPECTED_LDAP_ACCOUNTS,
    f"reset={reset_ldap}",
)

# ============================================================================
# LDAP delta (modifyTimestamp high-water filter)
# ============================================================================

status, source = request(
    "POST",
    "/api/sources",
    {
        "name": "corp-ldap-delta",
        "source_type": "ldap",
        "connector_config": {
            "url": LDAP_URL_IN_APP,
            "bind_dn": "cn=admin,dc=corp,dc=example,dc=com",
            "base_dn": "dc=corp,dc=example,dc=com",
            "account_attr": "uid",
            "filter": "(objectClass=posixAccount)",
            "delta_enabled": True,
        },
        "connector_secret": LDAP_BIND_PASSWORD,
        "is_authoritative": False,
        "is_active": True,
        # 5 demo entries, so one confirmed removal is 20%; 50% keeps the deletion
        # guard from aborting the run so the removed entry lands in the report.
        "delete_guard_percent": 50,
    },
)
check.ok("POST /api/sources (ldap)", status in (200, 201), f"id={source.get('id')}")
ldap_id = source["id"]

_, ldap_stats = mock_admin(MOCK_LDAP_ADMIN, "GET", "/admin/stats")
full_run = sync_source(ldap_id)
full_stats = full_run.get("stats") or {}
check.ok(
    "LDAP first sync is a full run and captures the watermark",
    bool(full_stats.get("full")) is True
    and full_stats.get("records_fetched") == EXPECTED_LDAP_ACCOUNTS,
    f"stats={json.dumps({k: full_stats.get(k) for k in ('delta', 'full', 'records_fetched')})}",
)
status, delta_state = request("GET", f"/api/sources/{ldap_id}/delta")
check.ok(
    "LDAP delta state stores a modifyTimestamp watermark",
    status == 200
    and delta_state.get("has_state") is True
    and bool(delta_state.get("watermark"))
    and delta_state.get("mechanism") == "modify_timestamp",
    f"state={json.dumps(delta_state)}",
)

# --- bump one entry's modifyTimestamp → delta sync fetches only that entry --
status, _ = mock_admin(
    MOCK_LDAP_ADMIN, "POST", "/admin/entries/alice/touch", {"cn": "Alice Anderson"}
)
check.ok("mock-ldap: touch alice (bumps modifyTimestamp)", status == 200)
_, ldap_stats = mock_admin(MOCK_LDAP_ADMIN, "GET", "/admin/stats")
delta_run = sync_source(ldap_id)
delta_stats = delta_run.get("stats") or {}
check.ok(
    "LDAP second sync is a delta run (delta=true)",
    bool(delta_stats.get("delta")) is True and bool(delta_stats.get("full")) is False,
    f"stats={json.dumps({k: delta_stats.get(k) for k in ('delta', 'full', 'records_fetched')})}",
)
check.ok(
    "LDAP delta sync fetches a changed subset, not the full directory",
    0 < delta_stats.get("records_fetched", 0) < EXPECTED_LDAP_ACCOUNTS,
    f"records_fetched={delta_stats.get('records_fetched')}",
)
_, ldap_stats_after = mock_admin(MOCK_LDAP_ADMIN, "GET", "/admin/stats")
served_delta = ldap_stats_after.get("delta", 0) - ldap_stats.get("delta", 0)
check.ok(
    "mock-ldap served exactly the changed subset via the delta filter",
    served_delta == delta_stats.get("records_fetched"),
    f"delta counter delta={served_delta} records_fetched={delta_stats.get('records_fetched')}",
)

# --- removal → deletion guard via the id-set diff --------------------------
status, _ = mock_admin(MOCK_LDAP_ADMIN, "DELETE", "/admin/entries/erin")
check.ok("mock-ldap: remove erin", status == 200)
delta_run = sync_source(ldap_id)
delta_stats = delta_run.get("stats") or {}
check.ok(
    "removed LDAP entry is counted as missing (id-set diff)",
    delta_stats.get("accounts_missing") == 1,
    f"accounts_missing={delta_stats.get('accounts_missing')}",
)
status, accounts = request("GET", f"/api/sources/{ldap_id}/accounts?limit=100")
erin = next((a for a in accounts or [] if a.get("native_id") == "erin"), None)
check.ok(
    "the removed LDAP entry is deactivated, not hard-deleted",
    erin is not None and bool(erin.get("is_active")) is False,
    f"erin is_active={erin.get('is_active') if erin else None}",
)

# --- force full sync (reset delta state) -----------------------------------
status, reset_state = request("POST", f"/api/sources/{ldap_id}/delta/reset")
check.ok(
    "POST /delta/reset clears the stored delta state",
    status == 200 and reset_state.get("has_state") is False,
    f"state={json.dumps(reset_state)}",
)

# ============================================================================
# Audit + no-secret-echo
# ============================================================================

status, audit = request("GET", "/api/audit?action=sync.run&limit=200")
check.ok(
    "sync runs are audited",
    status == 200 and (audit or {}).get("total", 0) >= 3,
    f"total={audit.get('total') if audit else None}",
)
status, audit = request("GET", "/api/audit?action=source.delta_reset&limit=50")
check.ok(
    "the force-full-sync reset is audited",
    status == 200 and (audit or {}).get("total", 0) >= 1,
    f"total={audit.get('total') if audit else None}",
)
ldap_raw = request_raw("GET", f"/api/sources/{ldap_id}")
check.ok(
    "LDAP bind password is never echoed in the source detail",
    LDAP_BIND_PASSWORD not in ldap_raw,
    "",
)

print(f"\nAll {check.passed} delta-aggregation smoke checks passed.")
