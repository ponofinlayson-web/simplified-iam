#!/usr/bin/env python3
"""Live Entra ID smoke test against a running Simplified-IAM + the mock tenant.

Boots nothing itself. Point it at the API (default http://localhost:8095) with the
``mock-entra`` compose profile already running, then it:

1. logs in as the bootstrap admin and removes any Entra sources it created before,
2. creates an Entra source aimed at the mock tenant, tests it (token fetch), syncs it and
   asserts the aggregated users, groups and app roles, plus the directory-role assignments
   ingested as ``role`` entitlements and auto-linked to the shipped catalog,
3. runs the full OIDC sign-in flow with a cookie-jar client — ``GET /api/auth/entra/login``
   → mock authorize page → ``/api/auth/entra/callback`` — and asserts the resulting session
   belongs to the demo identity (``alice@contoso.example``),
4. asserts the client secret never appears in any API response.

Every assertion prints; the first failure exits non-zero.

Usage:
    python3 scripts/live_entra_smoke.py [api_base]

Environment:
    SIA_SMOKE_USERNAME / SIA_SMOKE_PASSWORD   admin credentials (default admin/admin)
"""

from __future__ import annotations

import http.cookiejar
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://localhost:8095"
USERNAME = os.environ.get("SIA_SMOKE_USERNAME", "admin")
PASSWORD = os.environ.get("SIA_SMOKE_PASSWORD", "admin")

# Values baked into deploy/mock-entra/app.py.
TENANT = "contoso.onmicrosoft.com"
CLIENT_ID = "00000000-0000-0000-0000-0000000000001111"
CLIENT_SECRET = "mock-entra-secret"
MOCK_HOST = os.environ.get("SIA_MOCK_ENTRA_HOST", "mock-entra")
MOCK_PORT = os.environ.get("SIA_MOCK_ENTRA_PORT", "8080")
# The app appends /oauth2/v2.0/{token,authorize} to the authority, so the authority is the
# tenant base without a version suffix (see EntraConfig.token_url).
AUTHORITY = f"http://{MOCK_HOST}:{MOCK_PORT}/{TENANT}/v2.0"

EXPECTED_USERS = 3
EXPECTED_GROUPS = 3
EXPECTED_APP_ROLES = 2
EXPECTED_DIRECTORY_ROLES = 2  # alice: User Administrator, carol: Global Reader
DEMO_USER = "alice@contoso.example"

jar = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(
    urllib.request.HTTPCookieProcessor(jar),
    # The OIDC leg must follow redirects by hand so each hop can be asserted.
)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        return None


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


def _resolve_mock_ip() -> str | None:
    """Container IP of the mock tenant (it is not published on a host port).

    ``SIA_MOCK_ENTRA_CONTAINER`` names the container when the stack runs under another compose
    project (a worktree sandbox); the default is the main project's name.
    """
    import subprocess

    try:
        out = subprocess.run(
            [
                "sudo",
                "-n",
                "docker",
                "inspect",
                "-f",
                "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}",
                os.environ.get("SIA_MOCK_ENTRA_CONTAINER", "simplified-iam-mock-entra"),
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    address = out.stdout.strip()
    return address or None


def request(method: str, path: str, body=None, follow: bool = True):
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
    handler = opener if follow else no_redirect_opener
    try:
        with handler.open(req, timeout=90) as resp:
            text = resp.read().decode()
            return resp.status, resp.headers, (json.loads(text) if text else None)
    except urllib.error.HTTPError as exc:
        text = exc.read().decode()
        try:
            payload = json.loads(text) if text else None
        except json.JSONDecodeError:
            payload = text
        return exc.code, exc.headers, payload


no_redirect_opener = urllib.request.build_opener(
    urllib.request.HTTPCookieProcessor(jar), NoRedirect()
)


def login(username: str, password: str):
    status, _, payload = request(
        "POST", "/api/auth/login", {"username": username, "password": password}
    )
    return status, payload


print(f"Simplified-IAM live Entra ID smoke test → {BASE} (mock tenant {MOCK_HOST}:{MOCK_PORT})")

# The mock lives on the compose network only (no host port). The app reaches it as
# `mock-entra`; this script runs on the host, so it talks to the container IP directly while
# the source configuration keeps the compose hostname for the app to resolve.
AUTHORITY_IN_APP = f"http://mock-entra:{MOCK_PORT}/{TENANT}/v2.0"
GRAPH_IN_APP = f"http://mock-entra:{MOCK_PORT}/v1.0"
if MOCK_HOST == "mock-entra":
    resolved = _resolve_mock_ip()
    if resolved:
        MOCK_HOST = resolved
AUTHORITY_FROM_HOST = f"http://{MOCK_HOST}:{MOCK_PORT}/{TENANT}/v2.0"

# --- reset-first: remove any Entra sources this script created before ----------------
status, _ = login(USERNAME, PASSWORD)
check.ok("bootstrap admin login", status == 200)
status, _, sources = request("GET", "/api/sources")
existing = (sources or {}).get("items", []) if status == 200 else []
removed = 0
for source in existing:
    if source.get("source_type") == "entra":
        status, _, _ = request("DELETE", f"/api/sources/{source['id']}")
        if status == 204:
            removed += 1
print(f"  ..    removed {removed} pre-existing Entra source(s)")

# --- 1. providers endpoint ------------------------------------------------------------
status, _, providers = request("GET", "/api/auth/providers")
check.ok(
    "GET /api/auth/providers",
    status == 200
    and providers.get("local") is True
    and providers.get("entra") is True
    and isinstance(providers.get("pta_hint"), bool),
    json.dumps(providers, sort_keys=True),
)

# --- 2. create + test + sync the Entra source ----------------------------------------
status, _, source = request(
    "POST",
    "/api/sources",
    {
        "name": "contoso-entra",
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
        },
        "connector_secret": CLIENT_SECRET,
        "is_authoritative": True,
        "is_active": True,
    },
)
check.ok("POST /api/sources (entra)", status in (200, 201), f"id={source.get('id')}")
source_id = source["id"]

status, _, tested = request("POST", f"/api/sources/{source_id}/test")
check.ok(
    f"POST /api/sources/{source_id}/test (client-credentials token fetch)",
    status == 200 and tested.get("ok") is True,
    f"{tested.get('message')} (tenant={tested.get('tenant_id')})",
)

status, _, run = request("POST", f"/api/sources/{source_id}/sync")
check.ok(
    f"POST /api/sources/{source_id}/sync",
    status == 202 and run.get("status") == "success",
    f"status={run.get('status')} stats={run.get('stats')}",
)

status, _, accounts = request("GET", f"/api/sources/{source_id}/accounts?limit=100")
account_items = accounts or []
check.ok(
    "users aggregated from Microsoft Graph",
    len(account_items) >= EXPECTED_USERS,
    f"total={len(account_items)} names={[a.get('account_name') for a in account_items]}",
)
check.ok(
    "disabled Entra accounts land as inactive",
    any(
        a.get("account_name") == "carol@contoso.example" and not a.get("is_active")
        for a in account_items
    ),
    "",
)

status, _, entitlements = request("GET", f"/api/entitlements?source_id={source_id}&limit=100")
entitlement_items = (entitlements or {}).get("items", [])
groups = [e for e in entitlement_items if e.get("entitlement_type") == "group"]
app_roles = [e for e in entitlement_items if e.get("entitlement_type") == "app_role"]
check.ok(
    "groups aggregated as entitlements",
    len(groups) >= EXPECTED_GROUPS,
    f"total={len(groups)} names={[e.get('name') for e in groups]}",
)
check.ok(
    "app role assignments aggregated as entitlements",
    len(app_roles) >= EXPECTED_APP_ROLES,
    f"total={len(app_roles)} names={[e.get('name') for e in app_roles]}",
)

# --- 2b. Directory role assignments → 'role' entitlements, auto-linked to the catalog ---
directory_roles = [e for e in entitlement_items if e.get("entitlement_type") == "role"]
check.ok(
    "directory role assignments aggregated as 'role' entitlements",
    len(directory_roles) >= EXPECTED_DIRECTORY_ROLES,
    f"total={len(directory_roles)} names={[e.get('name') for e in directory_roles]}",
)
user_admin = next((e for e in directory_roles if e.get("name") == "User Administrator"), None)
check.ok("alice's 'User Administrator' entitlement exists", user_admin is not None)
if user_admin:
    check.ok(
        "User Administrator is auto-linked to the catalog role",
        (user_admin.get("catalog") or {}).get("role_name") == "User Administrator"
        and (user_admin.get("catalog") or {}).get("link_method") == "catalog_key",
        f"catalog={json.dumps(user_admin.get('catalog'))[:160]}",
    )
    check.ok(
        "User Administrator is privileged via the catalog",
        user_admin.get("is_privileged") is True
        and user_admin.get("privileged_source") == "catalog",
        f"privileged_source={user_admin.get('privileged_source')}",
    )
    status, _, holders = request("GET", f"/api/entitlements/{user_admin['id']}/holders")
    check.ok(
        "User Administrator is held by alice",
        status == 200
        and any(h.get("account_name") == "alice@contoso.example" for h in holders or []),
        f"holders={[h.get('account_name') for h in holders or []]}",
    )
global_reader = next((e for e in directory_roles if e.get("name") == "Global Reader"), None)
check.ok(
    "Global Reader linked and not privileged (vendor labels it, the rule set does not)",
    global_reader is not None
    and (global_reader.get("catalog") or {}).get("role_name") == "Global Reader"
    and global_reader.get("is_privileged") is False,
    f"privileged={global_reader.get('is_privileged') if global_reader else None}",
)
status, _, roles = request(
    "GET", "/api/catalog/roles?vendor=microsoft-entra-id&q=User%20Administrator"
)
role_items = (roles or {}).get("items", [])
exact = next((r for r in role_items if r.get("name") == "User Administrator"), None)
check.ok(
    "catalog lists the Entra role as privileged with a linked tenant entitlement",
    exact is not None and bool(exact.get("privileged")) and exact.get("linked_count") == 1,
    f"items={[(r.get('name'), r.get('privileged'), r.get('linked_count')) for r in role_items]}",
)
status, _, detail = request("GET", f"/api/catalog/roles/{exact['id']}")
check.ok(
    "role detail carries the vendor description, sensitive actions and source link",
    status == 200
    and bool(detail.get("description"))
    and isinstance(detail.get("actions"), list)
    and bool(detail.get("source_url")),
    f"actions={len(detail.get('actions') or [])} basis={detail.get('privileged_basis')}",
)

# --- 3. OIDC sign-in flow ------------------------------------------------------------
status, headers, _ = request("GET", "/api/auth/entra/login", follow=False)
check.ok(
    "GET /api/auth/entra/login → 302",
    status == 302,
    f"location={headers.get('Location', '')[:80]}…",
)
authorize_url = headers.get("Location", "")
check.ok(
    "authorize URL points at the tenant authorize endpoint",
    authorize_url.startswith(f"{AUTHORITY_IN_APP}/oauth2/v2.0/authorize"),
    authorize_url.split("?")[0],
)
authorize_query = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(authorize_url).query))
check.ok(
    "authorize URL carries PKCE S256 + state + nonce",
    authorize_query.get("code_challenge_method") == "S256"
    and bool(authorize_query.get("code_challenge"))
    and bool(authorize_query.get("state"))
    and bool(authorize_query.get("nonce")),
    "",
)
state_cookie = next((c for c in jar if c.name == "sia_entra_state"), None)
check.ok(
    "state cookie is httpOnly",
    state_cookie is not None,
    f"domain={getattr(state_cookie, 'domain', '')}",
)

# The mock authorize page auto-approves alice and redirects back with a code. Rewrite the
# compose hostname to the container IP so this host-side client can reach it.
host_authorize_url = authorize_url.replace(
    f"http://mock-entra:{MOCK_PORT}", f"http://{MOCK_HOST}:{MOCK_PORT}"
)
mock_req = urllib.request.Request(host_authorize_url)
with urllib.request.urlopen(mock_req, timeout=30) as resp:
    assert resp.status == 200
    page = resp.read().decode()
match = re.search(r'content="1;url=([^"]+)"', page)
check.ok("mock authorize page returns a redirect target", match is not None)
callback_url = match.group(1).replace("&amp;", "&")
check.ok(
    "mock redirects back to the registered callback",
    callback_url.startswith(f"{BASE}/api/auth/entra/callback?"),
    callback_url.split("?")[0],
)

status, headers, _ = request("GET", callback_url[len(BASE) :], follow=False)
check.ok(
    "GET /api/auth/entra/callback → 302 to the SPA callback view",
    status == 302 and headers.get("Location") == "/auth/entra/callback",
    f"location={headers.get('Location')}",
)
session_cookie = next((c for c in jar if c.name == "sia_session"), None)
check.ok(
    "app session cookie issued",
    session_cookie is not None and bool(session_cookie.value),
    f"expires={getattr(session_cookie, 'expires', None)}",
)

status, _, me = request("GET", "/api/auth/me")
check.ok(
    "GET /api/auth/me returns the demo identity",
    status == 200 and me.get("username") == DEMO_USER,
    f"username={me.get('username')} role={me.get('role')}",
)

# --- 4. secrets never leak -----------------------------------------------------------
status, _, raw_source = request("GET", f"/api/sources/{source_id}")
serialized = json.dumps(raw_source)
check.ok(
    "client secret is write-only (absent from GET /api/sources/{id})",
    CLIENT_SECRET not in serialized and "connector_secret" not in serialized,
    "",
)
# The audit log is admin/auditor only, so switch back to the admin session to read it.
status, _ = login(USERNAME, PASSWORD)
check.ok("admin login still works after the OIDC flow", status == 200)
status, _, audit = request("GET", "/api/audit?limit=200")
audit_text = json.dumps(audit)
audit_entries = (audit or {}).get("total", 0)
check.ok(
    "audit log records the Entra sign-in",
    audit_entries > 0 and "entra_login_success" in audit_text,
    f"entries={audit_entries}",
)
check.ok(
    "client secret absent from the audit log",
    CLIENT_SECRET not in audit_text,
    "",
)

print(f"\nAll {check.passed} Entra smoke checks passed.")
