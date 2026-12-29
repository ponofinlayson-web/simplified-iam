#!/usr/bin/env python3
"""Live delta-aggregation smoke test for the Phase O2 directory connectors.

Boots nothing itself. Point it at a running Simplified-IAM that has the ``mock-entra`` and
``mock-ldap`` compose profiles up (and can resolve their compose hostnames), then it:

1. logs in as the bootstrap admin and removes any Entra / LDAP sources it created before,
2. resets both mock directories and proves the Entra delta path: a first sync is a full
   snapshot that captures the Graph ``@odata.deltaLink``; after a mutation the next sync is
   a delta that fetches only the changed subset (asserted against the mock's served counter);
   a removed object lands in the missing-account report rather than being hard-deleted; and a
   simulated ``resyncRequired`` falls back to a full read,
3. proves the LDAP delta path against ``mock-ldap``: a full sync captures the modifyTimestamp
   watermark, a touched entry makes the next sync fetch only that entry (modifyTimestamp >=
   watermark), and a removed entry is caught by the deletion guard,
4. asserts audit entries exist for each sync and for the force-full-sync reset, and that the
   connector secret / bind password never appears in any API response.

Every assertion prints; the first failure exits non-zero. stdlib only, and written to run
*inside the app container* (where ``mock-entra`` / ``mock-ldap`` resolve):

    docker cp scripts/live_delta_smoke.py <app-container>:/tmp/ && \
    docker exec -e PYTHONPATH=/app <app-container> /app/.venv/bin/python /tmp/live_delta_smoke.py http://127.0.0.1:8095

Usage:
    python3 scripts/live_delta_smoke.py [api_base]

Environment:
    SIA_SMOKE_USERNAME / SIA_SMOKE_PASSWORD   admin credentials (default admin/admin)
    SIA_MOCK_ENTRA_HOST / SIA_MOCK_LDAP_HOST  compose hostnames (default mock-entra / mock-ldap)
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

MOCK_ENTRA_HOST = os.environ.get("SIA_MOCK_ENTRA_HOST", "mock-entra")
MOCK_LDAP_HOST = os.environ.get("SIA_MOCK_LDAP_HOST", "mock-ldap")
MOCK_ENTRA_ADMIN = f"http://{MOCK_ENTRA_HOST}:8080"
MOCK_LDAP_ADMIN = f"http://{MOCK_LDAP_HOST}:8080"

# Values baked into deploy/mock-entra/app.py.
TENANT = "contoso.onmicrosoft.com"
CLIENT_ID = "00000000-0000-0000-0000-0000000000001111"
CLIENT_SECRET = "mock-entra-secret"
LDAP_BIND_PASSWORD = "mock-ldap-password"
# The app resolves the compose hostnames (it runs on the compose network).
GRAPH_IN_APP = "http://mock-entra:8080/v1.0"
AUTHORITY_IN_APP = f"http://mock-entra:8080/{TENANT}/v2.0"
LDAP_URL_IN_APP = "ldap://mock-ldap:389"

EXPECTED_USERS = 3
EXPECTED_GROUPS = 3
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


print(f"Simplified-IAM live delta-aggregation smoke test → {BASE}")
print(f"  mock-entra admin: {MOCK_ENTRA_ADMIN}   mock-ldap admin: {MOCK_LDAP_ADMIN}")

# --- reset-first ------------------------------------------------------------
status, _ = login(USERNAME, PASSWORD)
check.ok("bootstrap admin login", status == 200)
status, _ = request("GET", "/api/sources?limit=500")
check.ok("GET /api/sources", status == 200)
removed_entra = remove_existing("entra")
removed_ldap = remove_existing("ldap")
print(f"  ..    removed {removed_entra} Entra and {removed_ldap} LDAP source(s) from prior runs")

status, reset = mock_admin(MOCK_ENTRA_ADMIN, "POST", "/admin/reset")
check.ok(
    "mock-entra /admin/reset",
    status == 200 and reset.get("users") == EXPECTED_USERS,
    f"reset={reset}",
)
status, reset_ldap = mock_admin(MOCK_LDAP_ADMIN, "POST", "/admin/reset")
check.ok(
    "mock-ldap /admin/reset",
    status == 200 and reset_ldap.get("entries") == EXPECTED_LDAP_ACCOUNTS,
    f"reset={reset_ldap}",
)

# ============================================================================
# Entra delta (Microsoft Graph delta query)
# ============================================================================

status, source = request(
    "POST",
    "/api/sources",
    {
        "name": "contoso-entra-delta",
        "source_type": "entra",
        "connector_config": {
            "tenant_id": TENANT,
            "client_id": CLIENT_ID,
            "domain": "contoso.example",
            "graph_base": GRAPH_IN_APP,
            "authority": AUTHORITY_IN_APP,
            "page_size": 2,
            "include_groups": True,
            "include_app_roles": True,
            "include_directory_roles": True,
        },
        "connector_secret": CLIENT_SECRET,
        "is_authoritative": True,
        "is_active": True,
        # The demo tenant has only 3 users, so a single confirmed removal is 33%;
        # raise the guard above the default 10% so the *explicit* @removed tombstone
        # lands in the missing-account report instead of tripping the mass-delete abort.
        "delete_guard_percent": 50,
    },
)
check.ok("POST /api/sources (entra)", status in (200, 201), f"id={source.get('id')}")
entra_id = source["id"]

# --- first run: full snapshot, capture deltaLink ----------------------------
_, stats_before = mock_admin(MOCK_ENTRA_ADMIN, "GET", "/admin/stats")
full_run = sync_source(entra_id)
full_stats = full_run.get("stats") or {}
check.ok(
    "Entra first sync is a full run (delta=false)",
    bool(full_stats.get("full")) is True and bool(full_stats.get("delta")) is False,
    f"stats={json.dumps({k: full_stats.get(k) for k in ('delta', 'full', 'records_fetched')})}",
)
check.ok(
    "Entra first sync fetches the full user+group snapshot",
    full_stats.get("records_fetched") == EXPECTED_USERS + EXPECTED_GROUPS,
    f"records_fetched={full_stats.get('records_fetched')}",
)

status, delta_state = request("GET", f"/api/sources/{entra_id}/delta")
check.ok(
    "delta state stored after the first Entra sync",
    status == 200
    and delta_state.get("has_state") is True
    and delta_state.get("delta_enabled") is True,
    f"state={json.dumps(delta_state)}",
)
check.ok(
    "Entra delta state carries a Graph delta link (not the raw token)",
    delta_state.get("has_delta_link") is True and delta_state.get("mechanism") == "graph_delta",
    f"mechanism={delta_state.get('mechanism')}",
)
_, stats_after = mock_admin(MOCK_ENTRA_ADMIN, "GET", "/admin/stats")
check.ok(
    "mock-entra served the full user set on the first (link-less) delta read",
    stats_after.get("users_delta_served", 0)
    == stats_before.get("users_delta_served", 0) + EXPECTED_USERS,
    f"served={stats_after.get('users_delta_served')}",
)

# --- mutate one user, delta sync fetches only that user ---------------------
# displayName is the one attribute the account API exposes, so it is the cleanest
# proof that a delta change was actually applied (attributes[] is not in AccountOut).
status, _ = mock_admin(
    MOCK_ENTRA_ADMIN, "POST", "/admin/users/user-bob/touch", {"displayName": "Robert Brown"}
)
check.ok("mock-entra: touch user-bob", status == 200)
_, stats_before = mock_admin(MOCK_ENTRA_ADMIN, "GET", "/admin/stats")
delta_run = sync_source(entra_id)
delta_stats = delta_run.get("stats") or {}
check.ok(
    "Entra second sync is a delta run (delta=true)",
    bool(delta_stats.get("delta")) is True and bool(delta_stats.get("full")) is False,
    f"stats={json.dumps({k: delta_stats.get(k) for k in ('delta', 'full', 'records_fetched')})}",
)
check.ok(
    "Entra delta sync fetches only the changed user subset",
    delta_stats.get("records_fetched") == 1,
    f"records_fetched={delta_stats.get('records_fetched')}",
)
_, stats_after = mock_admin(MOCK_ENTRA_ADMIN, "GET", "/admin/stats")
check.ok(
    "mock-entra served exactly the changed user on the delta read",
    stats_after.get("users_delta_served", 0) == stats_before.get("users_delta_served", 0) + 1,
    f"served delta="
    f"{stats_after.get('users_delta_served', 0) - stats_before.get('users_delta_served', 0)}",
)
status, accounts = request("GET", f"/api/sources/{entra_id}/accounts?limit=100")
bob = next((a for a in accounts or [] if a.get("native_id") == "user-bob"), None)
check.ok(
    "the changed user's attribute is reflected on the account",
    bob is not None and bob.get("display_name") == "Robert Brown",
    f"bob={json.dumps(bob) if bob else None}",
)

# --- removed object → missing-account report, never a silent hard delete -----
status, _ = mock_admin(MOCK_ENTRA_ADMIN, "DELETE", "/admin/users/user-carol")
check.ok("mock-entra: remove user-carol", status == 200)
delta_run = sync_source(entra_id)
delta_stats = delta_run.get("stats") or {}
check.ok(
    "removed Entra user is counted as missing (deletion guard)",
    delta_stats.get("accounts_missing") == 1,
    f"accounts_missing={delta_stats.get('accounts_missing')}",
)
status, accounts = request("GET", f"/api/sources/{entra_id}/accounts?limit=100")
carol = next((a for a in accounts or [] if a.get("native_id") == "user-carol"), None)
check.ok(
    "the removed user is deactivated, not hard-deleted",
    carol is not None and bool(carol.get("is_active")) is False,
    f"carol is_active={carol.get('is_active') if carol else None}",
)

# --- resyncRequired → full fallback ----------------------------------------
status, _ = mock_admin(MOCK_ENTRA_ADMIN, "POST", "/admin/reset")
check.ok("mock-entra: reset before resyncRequired fallback", status == 200)
status, _ = mock_admin(MOCK_ENTRA_ADMIN, "POST", "/admin/resync-required")
check.ok("mock-entra: signal resyncRequired", status == 200)
fallback_run = sync_source(entra_id)
fallback_stats = fallback_run.get("stats") or {}
check.ok(
    "expired delta link falls back to a full sync",
    bool(fallback_stats.get("full")) is True,
    f"stats={json.dumps({k: fallback_stats.get(k) for k in ('delta', 'full', 'records_fetched')})}",
)
check.ok(
    "the full fallback re-reads the users in full",
    fallback_stats.get("records_fetched") >= EXPECTED_USERS,
    f"records_fetched={fallback_stats.get('records_fetched')}",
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
    status == 200 and (audit or {}).get("total", 0) >= 6,
    f"total={audit.get('total') if audit else None}",
)
status, audit = request("GET", "/api/audit?action=source.delta_reset&limit=50")
check.ok(
    "the force-full-sync reset is audited",
    status == 200 and (audit or {}).get("total", 0) >= 1,
    f"total={audit.get('total') if audit else None}",
)
entra_raw = request_raw("GET", f"/api/sources/{entra_id}")
check.ok(
    "Entra client secret is never echoed in the source detail",
    CLIENT_SECRET not in entra_raw,
    "",
)
ldap_raw = request_raw("GET", f"/api/sources/{ldap_id}")
check.ok(
    "LDAP bind password is never echoed in the source detail",
    LDAP_BIND_PASSWORD not in ldap_raw,
    "",
)

print(f"\nAll {check.passed} delta-aggregation smoke checks passed.")
