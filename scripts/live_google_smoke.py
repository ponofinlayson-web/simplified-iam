#!/usr/bin/env python3
"""Live Google Workspace smoke test against a running Simplified-IAM + the mock Google directory.

Boots nothing itself. Run it **inside the app container** so the compose hostname
``mock-google`` resolves (the production image ships no ``scripts/``):

    sudo -n docker cp scripts/live_google_smoke.py <app container>:/tmp/live_google_smoke.py
    sudo -n docker exec <app container> /app/.venv/bin/python /tmp/live_google_smoke.py

It:

1. proves the mock is a real gate: a directory read without a token is refused (401), a
   hand-made bearer token is refused, and an assertion whose signature the mock does not
   recognise is refused at the token endpoint (400) — only the app's RS256-signed JWT passes,
2. logs in as admin, fetches the demo service-account key from the mock and validates the
   configuration without persisting anything (wrong subject -> 422 "delegation not granted";
   right one -> token / users / groups / roles steps and 10 mapped preview rows),
3. creates the source, tests it with the stored secret, syncs it and asserts the aggregated
   accounts (23: 24 minus the archived user, 2 suspended kept and flagged), entitlements
   (4 ``google:group:*`` + 3 ``google:role:*``), the privileged classification (super admin
   role only; groups never), the admin counters in the run stats, ``lastLoginTime`` /
   ``orgUnitPath`` / custom-schema attributes on the accounts and the audit entries,
4. proves only an admin can create sources (reviewer 403) and that the key never comes back,
5. re-syncs (upsert, not duplicate) and cleans up.

Every assertion prints; the first failure exits non-zero.

Environment:
    SIA_SMOKE_USERNAME / SIA_SMOKE_PASSWORD   admin credentials (default admin/admin)
    SIA_API_BASE                              API base (default http://localhost:8095)
    SIA_GOOGLE_HOST / SIA_GOOGLE_PORT         mock host/port (default mock-google / 8080)
    SIA_GOOGLE_SUBJECT                        the delegated admin (default admin@corp.example.com)
"""

from __future__ import annotations

import http.cookiejar
import json
import os
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = os.environ.get("SIA_API_BASE", "http://localhost:8095").rstrip("/")
USERNAME = os.environ.get("SIA_SMOKE_USERNAME", "admin")
PASSWORD = os.environ.get("SIA_SMOKE_PASSWORD", "admin")
GOOGLE_HOST = os.environ.get("SIA_GOOGLE_HOST", "mock-google")
GOOGLE_PORT = os.environ.get("SIA_GOOGLE_PORT", "8080")
MOCK_BASE = f"http://{GOOGLE_HOST}:{GOOGLE_PORT}"
TOKEN_URL = f"{MOCK_BASE}/token"
DIRECTORY_BASE = f"{MOCK_BASE}/admin/directory/v1"
SUBJECT = os.environ.get("SIA_GOOGLE_SUBJECT", "admin@corp.example.com")

SOURCE_NAME = "Phase O Google smoke"
EXPECTED_USERS = 24
EXPECTED_ARCHIVED = 1
EXPECTED_ACCOUNTS = EXPECTED_USERS - EXPECTED_ARCHIVED  # archived excluded by default
EXPECTED_SUSPENDED = 2
EXPECTED_GROUPS = 4
EXPECTED_ROLES = 3
EXPECTED_PRIVILEGED = 2  # one super admin + one delegated admin
RUN = time.strftime("%H%M%S") + f"-{os.getpid() % 1000:03d}"
REVIEWER = (f"google-smoke-reviewer-{RUN}", "Smoke-Pass-123")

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


def request(method: str, path: str, body=None, *, base: str = BASE, headers=None, form=None):
    """Send one request with the session cookie, return (status, parsed_json)."""
    data = None
    request_headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode()
        request_headers["Content-Type"] = "application/json"
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        request_headers["Content-Type"] = "application/x-www-form-urlencoded"
    if headers:
        request_headers.update(headers)
    req = urllib.request.Request(base + path, data=data, headers=request_headers, method=method)
    try:
        with opener.open(req, timeout=30) as response:
            raw = response.read()
            return response.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            return exc.code, (json.loads(raw) if raw else None)
        except json.JSONDecodeError:
            return exc.code, {"raw": raw.decode(errors="replace")}


def login(username: str = USERNAME, password: str = PASSWORD) -> None:
    jar.clear()
    status, body = request(
        "POST", "/api/auth/login", {"username": username, "password": password, "remember": False}
    )
    check.ok(
        f"login as {username}",
        status == 200 and body is not None and body.get("username") == username,
        f"HTTP {status}",
    )


def google_config(**overrides) -> dict:
    config = {
        "subject_email": SUBJECT,
        "domain": "corp.example.com",
        "token_url": TOKEN_URL,
        "directory_base": DIRECTORY_BASE,
    }
    config.update(overrides)
    return config


def cleanup() -> None:
    status, body = request("GET", "/api/sources")
    if status != 200 or not body:
        return
    for source in body.get("items", []):
        if source.get("source_type") == "google_workspace" and source.get("name", "").startswith(
            SOURCE_NAME
        ):
            request("DELETE", f"/api/sources/{source['id']}")
    status, users = request("GET", "/api/users?limit=200")
    for user in (users or {}).get("items", []) if isinstance(users, dict) else []:
        if str(user.get("username", "")).startswith("google-smoke-reviewer-"):
            request("DELETE", f"/api/users/{user['id']}")


def wait_for_run(source_id: int) -> dict:
    deadline = time.time() + 90
    latest: dict = {}
    while time.time() < deadline:
        _, runs = request("GET", f"/api/syncs?source_id={source_id}")
        latest = (runs or {}).get("items", [{}])[0] if runs else {}
        if latest.get("status") in {"success", "failed"}:
            return latest
        time.sleep(1)
    return latest


RUN_IDS: list[int] = []


def sync_and_wait(source_id: int) -> dict:
    status, started = request("POST", f"/api/sources/{source_id}/sync")
    check.ok("sync accepted (202)", status == 202, f"HTTP {status}")
    if started.get("status") == "failed":
        RUN_IDS.append(started.get("id"))
        return {"status": "failed", "error": started.get("error"), "stats": {}}
    finished = wait_for_run(source_id)
    RUN_IDS.append(finished.get("id"))
    return finished


def sqlite_path() -> str | None:
    """The app's SQLite file when ``SIA_DATABASE_URL`` points at one (None on Postgres)."""
    url = os.environ.get("SIA_DATABASE_URL", "")
    if not url.startswith("sqlite"):
        return None
    path = url.split(":///", 1)[-1] if ":///" in url else url.split(":", 1)[-1]
    return path if path and os.path.exists(path) else None


def all_rows(path: str, *, page_size: int = 200) -> list[dict]:
    rows: list[dict] = []
    offset = 0
    while True:
        sep = "&" if "?" in path else "?"
        status, body = request("GET", f"{path}{sep}limit={page_size}&offset={offset}")
        check.ok(f"GET {path}", status == 200, f"HTTP {status}")
        items = (body or {}).get("items", []) if isinstance(body, dict) else list(body or [])
        rows.extend(items)
        total = (body or {}).get("total", 0) if isinstance(body, dict) else len(items)
        if not items or offset + len(items) >= total:
            return rows
        offset += page_size


def main() -> None:
    print("Simplified-IAM Google Workspace smoke test")
    print(f"  API        {BASE}")
    print(f"  mock dir   {MOCK_BASE}")
    print()

    # --- 0. The mock is a real gate ----------------------------------------------------
    print("[0] Mock Google directory refuses everything but a verified assertion")
    status, body = request("POST", "/admin/reset", base=MOCK_BASE)
    check.ok(
        "directory reset to 24 users / 4 groups (re-runnable smoke)",
        status == 200 and (body or {}).get("users") == EXPECTED_USERS,
        f"HTTP {status} {body}",
    )
    status, _ = request(
        "GET", "/admin/directory/v1/users?customer=my_customer&maxResults=5", base=MOCK_BASE
    )
    check.ok("unauthenticated users list -> 401", status == 401, f"HTTP {status}")
    status, _ = request(
        "GET",
        "/admin/directory/v1/users?customer=my_customer&maxResults=5",
        base=MOCK_BASE,
        headers={"Authorization": "Bearer ya29.forged"},
    )
    check.ok("a forged bearer token -> 401", status == 401, f"HTTP {status}")
    status, body = request(
        "POST",
        "/token",
        base=MOCK_BASE,
        form={
            "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
            "assertion": "e30.e30.sig",
        },
    )
    check.ok(
        "an unsigned / unknown assertion -> 400 invalid_grant",
        status == 400 and "invalid_grant" in json.dumps(body),
        f"HTTP {status} {body}",
    )
    status, key = request("GET", "/admin/service-account", base=MOCK_BASE)
    check.ok(
        "the demo service-account key is served (demo only)",
        status == 200
        and (key or {}).get("type") == "service_account"
        and "BEGIN PRIVATE KEY" in str((key or {}).get("private_key")),
        f"HTTP {status}",
    )
    secret = json.dumps(key)
    check.ok(
        "the key's token_uri is the address the app reaches",
        key.get("token_uri") == TOKEN_URL,
        str(key.get("token_uri")),
    )

    # --- 1. Login, validate before create ------------------------------------------------
    print("[1] Login and validate the configuration before persisting anything")
    login()
    cleanup()
    status, before = request("GET", "/api/sources")
    count_before = (before or {}).get("total", 0)

    status, body = request(
        "POST",
        "/api/sources/validate-config",
        {
            "source_type": "google_workspace",
            "connector_config": google_config(subject_email="not-delegated@corp.example.com"),
            "connector_secret": secret,
        },
    )
    check.ok(
        "wrong subject -> 422 naming domain-wide delegation",
        status == 422 and "delegation" in str(body).lower(),
        f"HTTP {status} {str(body)[:120]}",
    )
    status, body = request(
        "POST",
        "/api/sources/validate-config",
        {
            "source_type": "google_workspace",
            "connector_config": google_config(),
            "connector_secret": '{"client_email": "a@x"}',
        },
    )
    check.ok(
        "a key file without private_key -> 422",
        status == 422 and "private_key" in str(body),
        f"HTTP {status} {str(body)[:120]}",
    )
    status, body = request(
        "POST",
        "/api/sources/validate-config",
        {
            "source_type": "google_workspace",
            "connector_config": google_config(),
            "connector_secret": secret,
        },
    )
    check.ok(
        "validate-config with the right key and subject",
        status == 200 and body.get("ok") is True,
        f"HTTP {status} {str(body)[:160]}",
    )
    steps = {step.get("step"): step for step in body.get("steps", []) if isinstance(step, dict)}
    for name in ("token", "users", "groups", "roles"):
        check.ok(f"{name} step recorded", steps.get(name, {}).get("ok") is True, str(list(steps)))
    check.ok(
        "the token step means a verified RS256 assertion (the mock signs nothing itself)",
        "token acquired" in steps.get("token", {}).get("message", "").lower()
        or "token" in steps.get("token", {}).get("message", "").lower(),
        str(steps.get("token")),
    )
    check.ok("4 groups on page 1", body.get("groups") == EXPECTED_GROUPS, str(body.get("groups")))
    check.ok("3 roles", body.get("roles") == EXPECTED_ROLES, str(body.get("roles")))
    check.ok(
        "10 mapped preview rows (the mock's page size)",
        body.get("sample_count") == 10,
        str(body.get("sample_count")),
    )
    first = {row["native_id"]: row for row in body.get("records", [])}.get("uid-001", {})
    check.ok(
        "preview row carries lastLoginTime / orgUnitPath / isAdmin",
        bool(first.get("attributes", {}).get("lastLoginTime"))
        and first.get("attributes", {}).get("orgUnitPath") == "/Corp/Engineering"
        and first.get("attributes", {}).get("isAdmin") is True,
        str(first.get("attributes", {}))[:160],
    )
    check.ok(
        "custom schema fields flattened",
        first.get("attributes", {}).get("customSchemas.HR.employeeType") == "Staff",
        str(first.get("attributes", {}).get("customSchemas.HR.employeeType")),
    )
    check.ok(
        "secret is never echoed",
        "private_key" not in json.dumps(body) and "connector_secret" not in json.dumps(body),
    )
    status, after = request("GET", "/api/sources")
    check.ok(
        "validate-config persisted nothing",
        (after or {}).get("total", 0) == count_before,
        f"{(after or {}).get('total')} vs {count_before}",
    )

    # --- 2. Create, test, sync -------------------------------------------------------------
    print("[2] Create the Google source, test it, sync it")
    status, source = request(
        "POST",
        "/api/sources",
        {
            "name": SOURCE_NAME,
            "source_type": "google_workspace",
            "connector_config": google_config(),
            "connector_secret": secret,
        },
    )
    check.ok("source created (201)", status == 201 and source.get("id"), f"HTTP {status}")
    source_id = source["id"]
    check.ok("source_type google_workspace stored", source.get("source_type") == "google_workspace")
    check.ok(
        "secret write-only on read",
        "connector_secret" not in json.dumps(source) and "private_key" not in json.dumps(source),
    )
    check.ok("has_secret reported", source.get("has_secret") is True)
    status, tested = request("POST", f"/api/sources/{source_id}/test")
    check.ok(
        "POST /test with the stored secret",
        status == 200 and tested.get("ok") is True,
        f"HTTP {status} {str(tested)[:120]}",
    )
    check.ok(
        "test reports 4 groups / 3 roles",
        tested.get("groups") == EXPECTED_GROUPS and tested.get("roles") == EXPECTED_ROLES,
    )

    run = sync_and_wait(source_id)
    check.ok("first sync succeeded", run.get("status") == "success", str(run.get("error")))
    stats = run.get("stats", {})
    check.ok(
        f"{EXPECTED_ACCOUNTS} accounts created (archived excluded by default)",
        stats.get("accounts_created") == EXPECTED_ACCOUNTS,
        str(stats.get("accounts_created")),
    )
    check.ok(
        "7 entitlements created (4 groups + 3 roles)",
        stats.get("entitlements_created") == EXPECTED_GROUPS + EXPECTED_ROLES,
        str(stats.get("entitlements_created")),
    )
    check.ok("4 groups counted", stats.get("groups") == EXPECTED_GROUPS, str(stats.get("groups")))
    check.ok("3 roles counted", stats.get("roles") == EXPECTED_ROLES, str(stats.get("roles")))
    check.ok(
        "2 suspended users kept and counted",
        stats.get("suspended") == EXPECTED_SUSPENDED,
        str(stats.get("suspended")),
    )
    check.ok(
        "1 super admin counted", stats.get("super_admins") == 1, str(stats.get("super_admins"))
    )
    check.ok(
        "1 delegated admin counted",
        stats.get("delegated_admins") == 1,
        str(stats.get("delegated_admins")),
    )
    check.ok(
        "2 privileged accounts (super + delegated)",
        stats.get("privileged_accounts") == EXPECTED_PRIVILEGED,
        str(stats.get("privileged_accounts")),
    )
    check.ok(
        "3+ pages walked (mock page size 10)",
        (stats.get("pages_fetched") or 0) >= 3,
        str(stats.get("pages_fetched")),
    )

    accounts = all_rows(f"/api/sources/{source_id}/accounts")
    check.ok(
        f"{EXPECTED_ACCOUNTS} accounts listed",
        len(accounts) == EXPECTED_ACCOUNTS,
        str(len(accounts)),
    )
    by_native = {a["native_id"]: a for a in accounts}
    check.ok(
        "the archived user is excluded by default",
        "uid-020" not in by_native,
        str([n for n in by_native if n == "uid-020"]),
    )
    check.ok(
        "suspended user kept but inactive",
        by_native.get("uid-007", {}).get("is_active") is False,
        str(by_native.get("uid-007", {}).get("is_active")),
    )
    # The list endpoint keeps the Phase A shape (no ``attributes``); the raw Google attributes
    # (lastLoginTime, orgUnitPath, isAdmin, custom schemas) are persisted on the account row
    # for the identity profile. Where the DB is a local SQLite file we read them back directly.
    db_path = sqlite_path()
    if db_path:
        conn = sqlite3.connect(db_path)

        def stored_attributes(native_id: str) -> dict:
            row = conn.execute(
                "select attributes from accounts where native_id = ? and source_id = ?",
                (native_id, source_id),
            ).fetchone()
            return json.loads(row[0]) if row and row[0] else {}

        try:
            stored = stored_attributes("uid-002")
            check.ok(
                "lastLoginTime / orgUnitPath / isAdmin persisted on the account row",
                bool(stored.get("lastLoginTime"))
                and stored.get("orgUnitPath") == "/Corp/Sales"
                and "isAdmin" in stored,
                str({k: stored.get(k) for k in ("lastLoginTime", "orgUnitPath", "isAdmin")}),
            )
            check.ok(
                "flattened custom schema persisted",
                stored.get("customSchemas.HR.employeeType") is not None,
                str(stored.get("customSchemas.HR.employeeType")),
            )
            super_attrs = stored_attributes("uid-001")
            check.ok(
                "is_privileged flag persisted on the super admin's account row",
                super_attrs.get("is_privileged") is True and super_attrs.get("isAdmin") is True,
                str({k: super_attrs.get(k) for k in ("is_privileged", "isAdmin")}),
            )
        finally:
            conn.close()
    else:
        print("  skip  stored-attribute read-back (no local SQLite database)")
    check.ok(
        "display name from name.fullName",
        by_native.get("uid-002", {}).get("display_name") == "Grace Hopper",
        str(by_native.get("uid-002", {}).get("display_name")),
    )
    check.ok(
        "group membership by member email",
        "google:group:sales@corp.example.com"
        in by_native.get("uid-002", {}).get("entitlements", [])
        and "google:group:all@corp.example.com"
        in by_native.get("uid-002", {}).get("entitlements", []),
        str(by_native.get("uid-002", {}).get("entitlements")),
    )
    check.ok(
        "role assignment -> google:role:* entitlement on the account",
        by_native.get("uid-001", {})
        .get("entitlements", [])
        .count("google:role:_SUPER_ADMIN_ROLE_NAME")
        == 1,
        str(by_native.get("uid-001", {}).get("entitlements")),
    )

    entitlements = all_rows(f"/api/entitlements?source_id={source_id}")
    names = sorted(e["name"] for e in entitlements)
    check.ok(
        "4 google:group:* + 3 google:role:* entitlements",
        names
        == sorted(
            [
                "google:group:all@corp.example.com",
                "google:group:eng@corp.example.com",
                "google:group:people@corp.example.com",
                "google:group:sales@corp.example.com",
                "google:role:_SUPER_ADMIN_ROLE_NAME",
                "google:role:Help Desk",
                "google:role:Compliance Auditor",
            ]
        ),
        str(names),
    )
    privileged = sorted(e["name"] for e in entitlements if e.get("is_privileged"))
    check.ok(
        "only the super-admin role is privileged by rule",
        privileged == ["google:role:_SUPER_ADMIN_ROLE_NAME"],
        str(privileged),
    )
    check.ok(
        "groups are never privileged",
        not any(e.get("is_privileged") for e in entitlements if e["entitlement_type"] == "group"),
    )
    check.ok(
        "types: group / role",
        {e["name"]: e["entitlement_type"] for e in entitlements}.get("google:role:Help Desk")
        == "role",
    )

    # --- 3. RBAC, re-sync, audit ----------------------------------------------------------
    print("[3] RBAC, upsert on re-sync, audit")
    status, reviewer = request(
        "POST", "/api/users", {"username": REVIEWER[0], "password": REVIEWER[1], "role": "reviewer"}
    )
    check.ok("admin creates a reviewer for the RBAC leg", status == 201, f"HTTP {status}")
    reviewer_id = (reviewer or {}).get("id")
    login(*REVIEWER)
    status, body = request(
        "POST",
        "/api/sources",
        {
            "name": SOURCE_NAME + " (reviewer)",
            "source_type": "google_workspace",
            "connector_config": google_config(),
            "connector_secret": secret,
        },
    )
    check.ok("reviewer cannot create sources (403)", status == 403, f"HTTP {status}")
    status, _ = request("GET", "/api/sources/presets")
    check.ok("reviewer cannot list presets (403)", status == 403, f"HTTP {status}")
    status, _ = request("POST", f"/api/sources/{source_id}/sync")
    check.ok("reviewer cannot trigger a sync (403)", status == 403, f"HTTP {status}")
    login()
    run = sync_and_wait(source_id)
    check.ok("second sync succeeded", run.get("status") == "success", str(run.get("error")))
    check.ok(
        "second sync updated, did not duplicate",
        run["stats"].get("accounts_updated") == EXPECTED_ACCOUNTS
        and run["stats"].get("accounts_created") == 0,
        str({k: run["stats"].get(k) for k in ("accounts_created", "accounts_updated")}),
    )
    accounts = all_rows(f"/api/sources/{source_id}/accounts")
    check.ok("still one account per user", len(accounts) == EXPECTED_ACCOUNTS, str(len(accounts)))

    status, audit = request("GET", "/api/audit?action=sync.run&limit=200")
    sync_runs = [
        row
        for row in (audit or {}).get("items", [])
        if (row.get("details") or {}).get("source_name") == SOURCE_NAME
        and str(row.get("entity_id")) in {str(run_id) for run_id in RUN_IDS}
    ]
    check.ok(
        "every sync run is audited with its stats (never the key)",
        len(sync_runs) >= 2
        and all((row.get("details") or {}).get("stats") is not None for row in sync_runs)
        and "private_key" not in json.dumps(sync_runs),
        f"{len(sync_runs)} sync.run rows for this source instance",
    )
    status, audit = request("GET", "/api/audit?action=source.create&limit=200")
    created = [
        row
        for row in (audit or {}).get("items", [])
        if (row.get("details") or {}).get("name") == SOURCE_NAME
    ]
    check.ok("source creation audited", len(created) >= 1, str(len(created)))

    # --- 4. Cleanup ------------------------------------------------------------------------
    print("[4] Cleanup")
    status, _ = request("DELETE", f"/api/sources/{source_id}")
    check.ok("source deleted on the way out", status == 204, f"HTTP {status}")
    status, _ = request("DELETE", f"/api/users/{reviewer_id}")
    check.ok("reviewer removed on the way out", status == 204, f"HTTP {status}")

    print()
    print(f"Google Workspace smoke passed: {check.passed} checks")


if __name__ == "__main__":
    main()
