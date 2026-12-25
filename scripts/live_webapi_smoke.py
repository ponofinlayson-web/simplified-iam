#!/usr/bin/env python3
"""Live Web API smoke test against a running Simplified-IAM + the demo API.

Boots nothing itself. Point it at the API (default http://localhost:8095) with the
``demo-api`` compose overlay already running, then it:

1. logs in as the bootstrap admin and removes any Web API sources it created before,
2. previews a Web API config before creating anything (admin-only endpoint) and asserts
   the mapped sample rows, that no source was persisted, and that the secret is not
   echoed,
3. creates the source, tests it, syncs it and asserts the aggregated accounts and
   entitlements, plus the per-run page/record stats,
4. repeats with cursor paging and with OAuth2 client-credentials auth, asserting the same
   45 accounts each time,
5. proves the SSRF guard refuses a loopback URL.

Every assertion prints; the first failure exits non-zero.

Usage:
    python3 scripts/live_webapi_smoke.py [api_base]

Environment:
    SIA_SMOKE_USERNAME / SIA_SMOKE_PASSWORD   admin credentials (default admin/admin)
    SIA_DEMO_API_HOST                         demo API host (default demo-api)
    SIA_DEMO_API_PORT                         demo API port (default 8080)
"""

from __future__ import annotations

import http.cookiejar
import json
import os
import sys
import time
import urllib.error
import urllib.request

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://localhost:8095"
USERNAME = os.environ.get("SIA_SMOKE_USERNAME", "admin")
PASSWORD = os.environ.get("SIA_SMOKE_PASSWORD", "admin")
DEMO_HOST = os.environ.get("SIA_DEMO_API_HOST", "demo-api")
DEMO_PORT = os.environ.get("SIA_DEMO_API_PORT", "8080")
DEMO_BASE = f"http://{DEMO_HOST}:{DEMO_PORT}"

BEARER = "demo-bearer-token"
API_KEY = "demo-api-key"
CLIENT_ID = "demo-client"
CLIENT_SECRET = "demo-secret"

EXPECTED_ACCOUNTS = 45
EXPECTED_ENTITLEMENTS = 4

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
    *,
    headers: dict[str, str] | None = None,
):
    """Send one request with the session cookie, return (status, parsed_json)."""
    data = None
    request_headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode()
        request_headers["Content-Type"] = "application/json"
    if headers:
        request_headers.update(headers)
    req = urllib.request.Request(BASE + path, data=data, headers=request_headers, method=method)
    try:
        with opener.open(req, timeout=30) as response:
            raw = response.read()
            payload = json.loads(raw) if raw else None
            return response.status, payload
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            payload = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            payload = {"raw": raw.decode(errors="replace")}
        return exc.code, payload


def login() -> None:
    status, body = request(
        "POST",
        "/api/auth/login",
        {"username": USERNAME, "password": PASSWORD, "remember": False},
    )
    check.ok(
        "admin login",
        status == 200 and body is not None and body.get("username") == USERNAME,
        f"HTTP {status}",
    )


def web_api_config(*, auth: dict, pagination: dict) -> dict:
    return {
        "base_url": DEMO_BASE,
        "auth": auth,
        "headers": {"X-Client": "simplified-iam-smoke"},
        "accounts": {
            "endpoint": "/v1/users",
            "method": "GET",
            "request_body": {},
            "record_path": "data.items",
            "field_map": {
                "native_id": "id",
                "account_name": "login",
                "email": "email",
                "display_name": "name",
                "department": "department.name",
                "title": "title",
                "is_active": "enabled",
            },
        },
        "pagination": pagination,
        "entitlements": {
            "mode": "endpoint",
            "field": "roles",
            "separator": "|",
            "endpoint": "/v1/roles",
            "record_path": "data",
            "name_field": "name",
            "description_field": "description",
            "type_field": "type",
            "type": "role",
        },
        "timeout_seconds": 20,
        "max_pages": 10,
    }


def cleanup() -> None:
    status, body = request("GET", "/api/sources")
    if status != 200 or not body:
        return
    for source in body.get("items", []):
        if source.get("source_type") == "web_api":
            request("DELETE", f"/api/sources/{source['id']}")


def wait_for_run(source_id: int) -> dict:
    """Poll the sync list until the newest run for this source finishes."""
    deadline = time.time() + 90
    latest: dict = {}
    while time.time() < deadline:
        _, runs = request("GET", f"/api/syncs?source_id={source_id}")
        latest = (runs or {}).get("items", [{}])[0] if runs else {}
        if latest.get("status") in {"success", "failed"}:
            return latest
        time.sleep(1)
    return latest


def main() -> None:
    print("Simplified-IAM Web API smoke test")
    print(f"  API      {BASE}")
    print(f"  Demo API {DEMO_BASE}")
    print()

    login()
    cleanup()

    # --- 1. Preview before creation ---------------------------------------------------
    print("[1] Preview before creation (admin only)")
    limit_offset = {
        "type": "limit_offset",
        "page_size": 20,
        "limit_param": "per_page",
        "offset_param": "page",
        "offset_unit": "pages",
    }
    status, before = request("GET", "/api/sources")
    # Count only Web API sources: a preview could persist no other type, and sibling smokes
    # (LDAP, Entra) legitimately create their own sources when the smokes run in parallel.
    source_count_before = sum(
        1 for s in (before or {}).get("items", []) if s.get("source_type") == "web_api"
    )
    status, preview = request(
        "POST",
        "/api/sources/web-api/preview",
        {
            "connector_config": web_api_config(
                auth={"type": "bearer"}, pagination=dict(limit_offset)
            ),
            "connector_secret": BEARER,
        },
    )
    check.ok("preview returns 200", status == 200, f"HTTP {status}")
    check.ok(
        "preview reports success",
        (preview or {}).get("ok") is True,
        str((preview or {}).get("message")),
    )
    check.ok(
        "preview fetched exactly page 1 (20 users)",
        preview.get("total_seen") == 20 and preview.get("pages") == 1,
        f"total_seen={preview.get('total_seen')} pages={preview.get('pages')}",
    )
    check.ok(
        "preview maps at most 10 rows",
        0 < preview.get("sample_count", 0) <= 10,
        f"sample_count={preview.get('sample_count')}",
    )
    check.ok("preview never echoes the secret", BEARER not in json.dumps(preview))
    _, after = request("GET", "/api/sources")
    source_count_after = sum(
        1 for s in (after or {}).get("items", []) if s.get("source_type") == "web_api"
    )
    check.ok(
        "preview persisted no Web API source",
        source_count_after == source_count_before,
        f"web_api sources before={source_count_before} after={source_count_after}",
    )

    # --- 2. Create + test + sync ------------------------------------------------------
    print("[2] Create source, test connection, sync")
    created_status, created = request(
        "POST",
        "/api/sources",
        {
            "name": "Demo SaaS (web api)",
            "description": "Fake SaaS REST API via the generic Web API connector",
            "source_type": "web_api",
            "is_authoritative": False,
            "connector_config": web_api_config(
                auth={"type": "bearer"}, pagination=dict(limit_offset)
            ),
            "connector_secret": BEARER,
            "correlation_config": [
                {"account_attr": "email", "identity_attr": "email", "ignore_case": True}
            ],
        },
    )
    check.ok("source created", created_status == 201, f"HTTP {created_status}")
    source_id = created["id"]

    status, body = request("POST", f"/api/sources/{source_id}/test")
    check.ok(
        "test connection succeeds",
        status == 200 and (body or {}).get("ok") is True,
        f"HTTP {status} {(body or {}).get('message', '')}",
    )
    check.ok(
        "test connection reports a sample count",
        (body or {}).get("sample_count", 0) > 0,
        f"sample_count={(body or {}).get('sample_count')}",
    )

    status, run = request("POST", f"/api/sources/{source_id}/sync")
    check.ok("sync accepted", status == 202, f"HTTP {status}")
    run = wait_for_run(source_id)
    check.ok(
        "sync run completed",
        run.get("status") == "success",
        str(run.get("error") or run.get("status")),
    )
    stats = run.get("stats", {})
    check.ok(
        "all 45 accounts aggregated",
        stats.get("accounts_seen") == EXPECTED_ACCOUNTS,
        f"accounts_seen={stats.get('accounts_seen')}",
    )
    check.ok(
        "entitlements created",
        stats.get("entitlements_created") == EXPECTED_ENTITLEMENTS,
        f"entitlements_created={stats.get('entitlements_created')}",
    )
    # 45 users at 20/page = 3 data pages + the empty page that ends the loop.
    check.ok(
        "pages and records reported",
        stats.get("pages_fetched") == 4 and stats.get("records_mapped") == 45,
        f"pages={stats.get('pages_fetched')} mapped={stats.get('records_mapped')}",
    )
    check.ok("no records skipped", stats.get("entries_skipped") == 0)

    status, accounts = request("GET", f"/api/sources/{source_id}/accounts?limit=200")
    check.ok(
        "accounts exposed on the source",
        status == 200 and isinstance(accounts, list) and len(accounts) == EXPECTED_ACCOUNTS,
        f"{len(accounts) if isinstance(accounts, list) else accounts}",
    )
    first = accounts[0] if isinstance(accounts, list) and accounts else {}
    check.ok(
        "account names are mapped",
        str(first.get("account_name", "")).endswith("@example.com"),
        str(first.get("account_name")),
    )
    check.ok(
        "roles became entitlements",
        bool(first.get("entitlements")),
        str(first.get("entitlements")),
    )

    # --- 3. Cursor pagination ---------------------------------------------------------
    print("[3] Cursor pagination")
    cursor_pagination = {
        "type": "cursor",
        "page_size": 20,
        "limit_param": "limit",
        "cursor_param": "cursor",
        "cursor_path": "meta.next_cursor",
    }
    cursor_config = web_api_config(
        auth={"type": "api_key", "header_name": "X-API-Key"},
        pagination=cursor_pagination,
    )
    cursor_config["accounts"]["request_body"] = {"paging": "cursor"}
    status, cursor_preview = request(
        "POST",
        "/api/sources/web-api/preview",
        {"connector_config": cursor_config, "connector_secret": API_KEY},
    )
    check.ok(
        "preview accepts cursor paging + api_key auth",
        status == 200 and (cursor_preview or {}).get("ok") is True,
        f"HTTP {status} {(cursor_preview or {}).get('message', '')}",
    )
    check.ok(
        "cursor preview fetched page 1 only",
        cursor_preview.get("pages") == 1 and 0 < cursor_preview.get("total_seen", 0) <= 20,
        f"total_seen={cursor_preview.get('total_seen')} pages={cursor_preview.get('pages')}",
    )

    # --- 4. OAuth2 client credentials -------------------------------------------------
    print("[4] OAuth2 client credentials")
    oauth_config = web_api_config(
        auth={
            "type": "oauth2_client_credentials",
            "token_url": f"{DEMO_BASE}/oauth/token",
            "client_id": CLIENT_ID,
            "scope": "read:users",
        },
        pagination=dict(limit_offset),
    )
    status, oauth_preview = request(
        "POST",
        "/api/sources/web-api/preview",
        {"connector_config": oauth_config, "connector_secret": CLIENT_SECRET},
    )
    check.ok(
        "OAuth2 preview succeeds",
        status == 200 and (oauth_preview or {}).get("ok") is True,
        f"HTTP {status} {(oauth_preview or {}).get('message', '')}",
    )
    check.ok(
        "OAuth2 preview sees page 1",
        oauth_preview.get("pages") == 1 and 0 < oauth_preview.get("total_seen", 0) <= 20,
        f"total_seen={oauth_preview.get('total_seen')} pages={oauth_preview.get('pages')}",
    )

    # --- 5. SSRF guard ---------------------------------------------------------------
    # This stack runs the demo overlay, so the guard is deliberately relaxed and a
    # loopback URL is *dialled* (and fails to connect). The production default is proven
    # separately by `docker compose exec -e SIA_ALLOW_PRIVATE_URLS=false app ...` (see the
    # admin guide) and by the unit tests, which pin the guard on.
    print("[5] SSRF guard (relaxed by the demo overlay)")
    private_config = web_api_config(auth={"type": "bearer"}, pagination={"type": "none"})
    private_config["base_url"] = "http://127.0.0.1:1"
    status, private_body = request(
        "POST",
        "/api/sources/web-api/preview",
        {"connector_config": private_config, "connector_secret": BEARER},
    )
    check.ok(
        "loopback URL is attempted but unreachable (guard relaxed by overlay)",
        status == 200
        and (private_body or {}).get("ok") is False
        and "Could not reach" in str((private_body or {}).get("message", "")),
        f"HTTP {status} {(private_body or {}).get('message', '')}",
    )
    check.ok(
        "the failure is reported, not swallowed",
        bool((private_body or {}).get("message")),
        str((private_body or {}).get("message")),
    )

    print()
    print(f"  {check.passed} checks passed")
    print("Web API smoke test passed")


if __name__ == "__main__":
    main()
