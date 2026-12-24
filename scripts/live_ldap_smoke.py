#!/usr/bin/env python3
"""Live LDAP smoke test against a running Simplified-IAM + glauth demo directory.

Boots nothing itself. It points at the API (default http://localhost:8095) and the glauth
container (default ldap://localhost:13890 / ldaps://localhost:1636), then:

1. logs in as the bootstrap admin,
2. creates an LDAP source, validates it, syncs it and asserts the aggregated counts,
3. creates a second source over **LDAPS** with the demo CA (`tls_ca_pem`) and
   `tls_verify` left at its default (true), validates + syncs it and asserts the *same*
   counts -- proving the private-CA path actually validates the server certificate,
4. performs a **PTA login** as a glauth user (`jdoe` / `jdoepass`) and asserts the session
   belongs to the expected identity.

Every assertion prints; the first failure exits non-zero. Reset-first idempotent: it
deletes any pre-existing LDAP sources it created before running.

Usage:
    python3 scripts/live_ldap_smoke.py [api_base] [ldap_host] [ldaps_host]

Environment:
    SIA_SMOKE_USERNAME / SIA_SMOKE_PASSWORD   admin credentials (default admin/admin)
    SIA_LDAP_HOST                              default ldap://localhost:13890
    SIA_LDAPS_HOST                             default ldaps://localhost:1636
"""

from __future__ import annotations

import http.cookiejar
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://localhost:8095"
LDAP_HOST = os.environ.get("SIA_LDAP_HOST", "ldap://localhost:13890")
LDAPS_HOST = os.environ.get("SIA_LDAPS_HOST", "ldaps://localhost:1636")
USERNAME = os.environ.get("SIA_SMOKE_USERNAME", "admin")
PASSWORD = os.environ.get("SIA_SMOKE_PASSWORD", "admin")
CA_PEM_PATH = Path(__file__).resolve().parent.parent / "deploy" / "glauth" / "directory-ca.pem"

SERVICE_DN = "cn=svc-iam,ou=svc,dc=corp,dc=example,dc=com"
SERVICE_PASSWORD = "iamsecret"
BASE_DN = "dc=corp,dc=example,dc=com"
PTA_USER = "jdoe"
PTA_PASSWORD = "jdoepass"

EXPECTED_ACCOUNTS = 6
EXPECTED_ENTITLEMENTS = 2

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
        with opener.open(req, timeout=90) as resp:
            text = resp.read().decode()
            return resp.status, (json.loads(text) if text else None)
    except urllib.error.HTTPError as exc:
        text = exc.read().decode()
        try:
            payload = json.loads(text) if text else None
        except json.JSONDecodeError:
            payload = text
        return exc.code, payload


def source_config(url: str, **extra) -> dict:
    # glauth is a POSIX-flavoured directory: no sAMAccountName, no group entries, and
    # memberOf points at OUs rather than group CNs. The connector handles all three
    # (configurable account attribute, optional group search, memberOf→CN normalisation).
    return {
        "url": url,
        "bind_dn": SERVICE_DN,
        "base_dn": BASE_DN,
        "filter": "(objectClass=posixAccount)",
        "page_size": 100,
        "account_attr": "uid",
        "entitlements_attr": "memberOf",
        "ignore_bind_account": True,
        **extra,
    }


def run_sync(source_id: int) -> dict:
    status, run = request("POST", f"/api/sources/{source_id}/sync")
    check.ok(
        f"POST /api/sources/{source_id}/sync",
        status == 202 and run.get("status") == "success",
        f"status={run.get('status')} stats={run.get('stats')}",
    )
    return run


def login(username: str, password: str) -> tuple[int, dict]:
    return request("POST", "/api/auth/login", {"username": username, "password": password})


print(f"Simplified-IAM live LDAP smoke test → {BASE} (directory {LDAP_HOST}, {LDAPS_HOST})")

# --- reset-first: remove any LDAP sources this script created before -----------------
status, _ = login(USERNAME, PASSWORD)
check.ok("bootstrap admin login", status == 200)
status, sources = request("GET", "/api/sources")
existing = (sources or {}).get("items", []) if status == 200 else []
removed = 0
for source in existing:
    if source.get("source_type") == "ldap":
        status, _ = request("DELETE", f"/api/sources/{source['id']}")
        if status == 204:
            removed += 1
print(f"  ..    removed {removed} pre-existing LDAP source(s)")

# --- 1. plain LDAP on the compose network -------------------------------------------
status, source = request(
    "POST",
    "/api/sources",
    {
        "name": "corp-directory",
        "source_type": "ldap",
        "connector_config": source_config("ldap://directory:389"),
        "connector_secret": SERVICE_PASSWORD,
        "is_authoritative": True,
        "is_active": True,
    },
)
check.ok("POST /api/sources (ldap)", status in (200, 201), f"id={source.get('id')}")
source_id = source["id"]

# Creating an authoritative source auto-creates an identity profile (auth_mode=local by
# default). Switch it to directory sign-in so PTA resolves jdoe through the LDAP source.
status, profiles = request("GET", "/api/identity-profiles")
profiles = profiles if isinstance(profiles, list) else []
profile = next((p for p in profiles if p.get("source_id") == source_id), None)
check.ok(
    "authoritative source auto-created its identity profile",
    profile is not None,
    f"id={(profile or {}).get('id')}",
)
status, pta_profile = request(
    "PUT",
    f"/api/identity-profiles/{profile['id']}",
    {
        "auth_mode": "ldap",
        "auth_source_id": source_id,
        "pta_username_attr": "uid",
        "attribute_mappings": [
            {"identity_attr": "email", "source_attr": "mail"},
            {"identity_attr": "first_name", "source_attr": "givenName"},
            {"identity_attr": "last_name", "source_attr": "sn"},
        ],
    },
)
check.ok(
    "PUT /api/identity-profiles/{id} (auth_mode=ldap)",
    status == 200 and pta_profile.get("auth_mode") == "ldap",
    f"auth_mode={pta_profile.get('auth_mode')}",
)

status, result = request("POST", f"/api/sources/{source_id}/test")
check.ok(
    f"POST /api/sources/{source_id}/test (bind + search)",
    status == 200 and result.get("ok") is True,
    f"{result.get('message')} (encryption={result.get('encryption')})",
)
check.ok(
    "plain source reports encryption=plain",
    result.get("encryption") == "plain",
    f"warnings={len(result.get('warnings') or [])}",
)

run_sync(source_id)
status, accounts = request("GET", f"/api/sources/{source_id}/accounts?limit=100")
total_accounts = len(accounts or [])
check.ok(
    "accounts aggregated from LDAP",
    total_accounts >= EXPECTED_ACCOUNTS,
    f"total={total_accounts}",
)
status, entitlements = request("GET", f"/api/entitlements?source_id={source_id}&limit=100")
total_entitlements = (entitlements or {}).get("total", 0)
check.ok(
    "entitlements aggregated from LDAP",
    total_entitlements >= EXPECTED_ENTITLEMENTS,
    f"total={total_entitlements}",
)

# --- 2. LDAPS with the demo CA, tls_verify left at its default (true) ----------------
if not CA_PEM_PATH.exists():
    raise SystemExit(f"missing demo CA bundle: {CA_PEM_PATH}")
ca_pem = CA_PEM_PATH.read_text()
status, ldaps_source = request(
    "POST",
    "/api/sources",
    {
        "name": "corp-directory-ldaps",
        "source_type": "ldap",
        "connector_config": source_config(
            "ldaps://directory:636", tls_ca_pem=ca_pem, tls_verify=True
        ),
        "connector_secret": SERVICE_PASSWORD,
        "is_active": True,
    },
)
check.ok(
    "POST /api/sources (ldaps + tls_ca_pem)", status in (200, 201), f"id={ldaps_source.get('id')}"
)
ldaps_source_id = ldaps_source["id"]

status, ldaps_result = request("POST", f"/api/sources/{ldaps_source_id}/test")
check.ok(
    f"POST /api/sources/{ldaps_source_id}/test (LDAPS + private CA)",
    status == 200 and ldaps_result.get("ok") is True,
    f"{ldaps_result.get('message')} (encryption={ldaps_result.get('encryption')}, "
    f"tls_verify={ldaps_result.get('tls_verify')})",
)
check.ok(
    "LDAPS source reports no warnings",
    ldaps_result.get("encryption") == "ldaps"
    and ldaps_result.get("tls_verify") is True
    and not ldaps_result.get("warnings"),
    f"warnings={ldaps_result.get('warnings')}",
)

run_sync(ldaps_source_id)
status, ldaps_accounts = request("GET", f"/api/sources/{ldaps_source_id}/accounts?limit=100")
ldaps_total_accounts = len(ldaps_accounts or [])
check.ok(
    "LDAPS sync aggregates the same account count",
    ldaps_total_accounts == total_accounts,
    f"ldaps={ldaps_total_accounts} plain={total_accounts}",
)
status, ldaps_entitlements = request(
    "GET", f"/api/entitlements?source_id={ldaps_source_id}&limit=100"
)
ldaps_total_entitlements = (ldaps_entitlements or {}).get("total", 0)
check.ok(
    "LDAPS sync aggregates the same entitlement count",
    ldaps_total_entitlements == total_entitlements,
    f"ldaps={ldaps_total_entitlements} plain={total_entitlements}",
)

# --- 3. PTA login as a glauth user ---------------------------------------------------
# The profile was created in step 1 so that the authoritative sync created identities
# with `identity_profile_id` set; PTA resolution depends on it.

request("POST", "/api/auth/logout")
status, me = login(PTA_USER, PTA_PASSWORD)
check.ok(
    "PTA login as jdoe (directory password)",
    status == 200 and me.get("username") == PTA_USER,
    f"username={me.get('username')} role={me.get('role')}",
)
status, who = request("GET", "/api/auth/me")
check.ok(
    "GET /api/auth/me returns the directory identity",
    status == 200 and who.get("username") == PTA_USER,
    f"username={who.get('username')}",
)

request("POST", "/api/auth/logout")
status, _ = login(PTA_USER, "definitely-wrong-password")
check.ok("wrong directory password → 401", status == 401)

print(f"\n{check.passed} checks passed")
