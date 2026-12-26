#!/usr/bin/env python3
"""Live SCIM 2.0 smoke test against a running Simplified-IAM + the mock SCIM server.

Boots nothing itself. Run it **inside the app container** so the compose hostname
``mock-scim`` resolves (the production image ships no ``scripts/``):

    sudo -n docker cp scripts/live_scim_smoke.py simplified-iam-app:/tmp/live_scim_smoke.py
    sudo -n docker exec simplified-iam-app /app/.venv/bin/python /tmp/live_scim_smoke.py

or from the host with ``SIA_SCIM_HOST`` pointing at a reachable address. It:

1. proves the mock refuses an unauthenticated ``GET /Users`` (401) and that the mock publishes
   no host port (that one is for the operator: ``docker port <mock-scim container>``),
2. lists the shipped presets (the connector pack's read-only registry),
3. validates a SCIM config with a wrong token (422), then with the right one (``total_results``
   64, 8 groups, membership mode, auth step results), without persisting anything,
4. creates the source, tests it, syncs it and asserts the aggregated accounts (64, 4 inactive,
   one home-only address, one with no email), entitlements (8 ``scim:group:*`` groups, none
   privileged), per-run page/record stats and the audit entries,
5. proves only an admin can set the privileged flag on an entitlement (reviewer 403), and that
   the manual override survives the next sync (groups are never auto-privileged),
6. removes a user from the directory, trips the deletion guard with a 1 % threshold (run
   fails, nothing applied), then re-syncs at the default threshold and sees the account
   flagged missing and deactivated — never deleted.

Every assertion prints; the first failure exits non-zero.

Environment:
    SIA_SMOKE_USERNAME / SIA_SMOKE_PASSWORD   admin credentials (default admin/admin)
    SIA_API_BASE                              API base (default http://localhost:8095)
    SIA_SCIM_HOST / SIA_SCIM_PORT             mock host/port (default mock-scim / 8080)
    SIA_SCIM_TOKEN                            mock bearer token (default mock-scim-token)
"""

from __future__ import annotations

import http.cookiejar
import json
import os
import time
import urllib.error
import urllib.request

BASE = os.environ.get("SIA_API_BASE", "http://localhost:8095").rstrip("/")
USERNAME = os.environ.get("SIA_SMOKE_USERNAME", "admin")
PASSWORD = os.environ.get("SIA_SMOKE_PASSWORD", "admin")
SCIM_HOST = os.environ.get("SIA_SCIM_HOST", "mock-scim")
SCIM_PORT = os.environ.get("SIA_SCIM_PORT", "8080")
SCIM_BASE = f"http://{SCIM_HOST}:{SCIM_PORT}"
TOKEN = os.environ.get("SIA_SCIM_TOKEN", "mock-scim-token")

SOURCE_NAME = "Phase O SCIM smoke"
EXPECTED_USERS = 64
EXPECTED_GROUPS = 8
EXPECTED_INACTIVE = 4
RUN = time.strftime("%H%M%S") + f"-{os.getpid() % 1000:03d}"
REVIEWER = (f"scim-smoke-reviewer-{RUN}", "Smoke-Pass-123")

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


def request(method: str, path: str, body=None, *, base: str = BASE, headers=None):
    """Send one request with the session cookie, return (status, parsed_json)."""
    data = None
    request_headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode()
        request_headers["Content-Type"] = "application/json"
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


def scim_config(**overrides) -> dict:
    config = {"base_url": SCIM_BASE, "auth": {"type": "bearer"}}
    config.update(overrides)
    return config


def cleanup() -> None:
    status, body = request("GET", "/api/sources")
    if status != 200 or not body:
        return
    for source in body.get("items", []):
        if source.get("source_type") == "scim" and source.get("name", "").startswith(SOURCE_NAME):
            request("DELETE", f"/api/sources/{source['id']}")
    # A previous run that died before its cleanup leaves its reviewer behind.
    status, users = request("GET", "/api/users?limit=200")
    for user in (users or {}).get("items", []) if isinstance(users, dict) else []:
        if str(user.get("username", "")).startswith("scim-smoke-reviewer-"):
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


def all_rows(path: str, *, page_size: int = 200) -> list[dict]:
    """Read every row of a list endpoint (``{items,total}`` or the bare Phase A list)."""
    rows: list[dict] = []
    offset = 0
    while True:
        sep = "&" if "?" in path else "?"
        status, body = request("GET", f"{path}{sep}limit={page_size}&offset={offset}")
        check.ok(f"GET {path}", status == 200, f"HTTP {status}")
        if isinstance(body, list):
            rows.extend(body)
            if len(body) < page_size:
                return rows
        else:
            items = (body or {}).get("items", [])
            rows.extend(items)
            if not items or offset + len(items) >= (body or {}).get("total", 0):
                return rows
        offset += page_size


def main() -> None:
    print("Simplified-IAM SCIM 2.0 smoke test")
    print(f"  API       {BASE}")
    print(f"  SCIM mock {SCIM_BASE}")
    print()

    # --- 0. The mock is a real gate: no token, no data ---------------------------------
    print("[0] Mock SCIM server refuses unauthenticated reads")
    status, body = request("POST", "/admin/reset", base=SCIM_BASE)
    check.ok(
        "directory reset to 64 users / 8 groups (re-runnable smoke)",
        status == 200 and body == {"users": 64, "groups": 8},
        f"HTTP {status} {body}",
    )
    status, body = request("GET", "/Users?startIndex=1&count=1", base=SCIM_BASE)
    check.ok("unauthenticated GET /Users -> 401", status == 401, f"HTTP {status}")
    check.ok(
        "SCIM error schema on 401",
        isinstance(body, dict)
        and "urn:ietf:params:scim:api:messages:2.0:Error" in (body.get("schemas") or []),
        str(body)[:80],
    )
    status, body = request(
        "GET",
        "/Users?startIndex=1&count=100",
        base=SCIM_BASE,
        headers={"Authorization": f"Bearer {TOKEN}"},
    )
    check.ok(
        "page-size cap honoured (count=100 -> 30 rows)",
        status == 200 and len((body or {}).get("Resources", [])) == 30,
        f"HTTP {status}, rows {len((body or {}).get('Resources', []))}",
    )

    # --- 1. Presets + login ------------------------------------------------------------
    print("[1] Login and connector-pack presets")
    login()
    status, presets = request("GET", "/api/sources/presets")
    codes = [item["code"] for item in (presets or {}).get("items", [])]
    check.ok(
        "GET /api/sources/presets lists the connector pack",
        status == 200
        and (presets or {}).get("total") == 3
        and set(codes) == {"hr_feed", "workday_raas", "sap_success_factors"},
        f"HTTP {status}, {codes}",
    )
    hr = next((item for item in (presets or {}).get("items", []) if item["code"] == "hr_feed"), {})
    check.ok(
        "HR preset is an authoritative delimited-file template",
        hr.get("source_type") == "delimited_file"
        and hr.get("is_authoritative") is True
        and bool(hr.get("identity_profile")),
    )
    cleanup()

    # --- 2. Validate before create (admin only) -----------------------------------------
    print("[2] Validate the configuration before persisting anything")
    status, before = request("GET", "/api/sources")
    count_before = (before or {}).get("total", 0)
    status, body = request(
        "POST",
        "/api/sources/validate-config",
        {"source_type": "scim", "connector_config": scim_config(), "connector_secret": "wrong"},
    )
    check.ok("wrong token -> 422", status == 422, f"HTTP {status}")
    status, body = request(
        "POST",
        "/api/sources/validate-config",
        {"source_type": "scim", "connector_config": scim_config(), "connector_secret": TOKEN},
    )
    check.ok(
        "validate-config with the right token",
        status == 200 and body.get("ok") is True,
        f"HTTP {status}",
    )
    steps = {step.get("step"): step for step in body.get("steps", []) if isinstance(step, dict)}
    check.ok("users step recorded", steps.get("users", {}).get("ok") is True, str(list(steps)))
    check.ok("groups step recorded", steps.get("groups", {}).get("ok") is True)
    check.ok(
        "preview is bounded", steps.get("users", {}).get("count", 99) <= 30, str(steps.get("users"))
    )
    check.ok(
        "total_results = 64 users",
        body.get("total_results") == EXPECTED_USERS,
        str(body.get("total_results")),
    )
    check.ok("8 groups", body.get("groups") == EXPECTED_GROUPS, str(body.get("groups")))
    check.ok(
        "membership from the user's groups[]",
        body.get("membership_mode") == "user_groups",
        str(body.get("membership_mode")),
    )
    check.ok(
        "sample rows mapped", 0 < body.get("sample_count", 0) <= 30, str(body.get("sample_count"))
    )
    preview_by_native = {row["native_id"]: row for row in body.get("records", [])}
    first = preview_by_native.get("user-001", {})
    check.ok(
        "enterprise extension: department mapped onto the account",
        first.get("department") == "Engineering",
        str(first.get("department")),
    )
    check.ok(
        "enterprise extension: employee number kept in attributes",
        first.get("attributes", {}).get("employeeNumber") == "E0001",
        str(first.get("attributes", {}).get("employeeNumber")),
    )
    check.ok(
        "secret is never echoed",
        TOKEN not in json.dumps(body) and "connector_secret" not in json.dumps(body),
    )
    status, after = request("GET", "/api/sources")
    check.ok(
        "validate-config persisted nothing",
        (after or {}).get("total", 0) == count_before,
        f"{(after or {}).get('total')} vs {count_before}",
    )

    # --- 3. Create, test, sync -----------------------------------------------------------
    print("[3] Create the SCIM source, test it, sync it")
    status, source = request(
        "POST",
        "/api/sources",
        {
            "name": SOURCE_NAME,
            "source_type": "scim",
            "connector_config": scim_config(),
            "connector_secret": TOKEN,
        },
    )
    check.ok("source created (201)", status == 201 and source.get("id"), f"HTTP {status}")
    source_id = source["id"]
    check.ok("source_type scim stored", source.get("source_type") == "scim")
    check.ok("secret write-only on read", "connector_secret" not in json.dumps(source))
    status, tested = request("POST", f"/api/sources/{source_id}/test")
    check.ok(
        "POST /test with the stored secret",
        status == 200 and tested.get("ok") is True,
        f"HTTP {status}",
    )
    check.ok(
        "test reports 64 users / 8 groups",
        tested.get("total_results") == EXPECTED_USERS and tested.get("groups") == EXPECTED_GROUPS,
    )

    run = sync_and_wait(source_id)
    check.ok("first sync succeeded", run.get("status") == "success", str(run.get("error")))
    stats = run.get("stats", {})
    check.ok(
        "64 accounts seen",
        stats.get("accounts_seen") == EXPECTED_USERS,
        str(stats.get("accounts_seen")),
    )
    check.ok(
        "64 accounts created",
        stats.get("accounts_created") == EXPECTED_USERS,
        str(stats.get("accounts_created")),
    )
    check.ok(
        "pages >= 3 (page-size cap walked)",
        (stats.get("pages_fetched") or 0) >= 3,
        str(stats.get("pages_fetched")),
    )
    check.ok("8 groups counted", stats.get("groups") == EXPECTED_GROUPS, str(stats.get("groups")))
    check.ok(
        "4 inactive users counted",
        stats.get("inactive_users") == EXPECTED_INACTIVE,
        str(stats.get("inactive_users")),
    )
    check.ok(
        "8 entitlements created (one per group)",
        stats.get("entitlements_created") == EXPECTED_GROUPS,
        str(stats.get("entitlements_created")),
    )
    check.ok(
        "no identities built (source is not authoritative; correlation is a separate step)",
        stats.get("identities_created") == 0,
        str(stats.get("identities_created")),
    )
    check.ok(
        "no records skipped (users without email stay accounts)",
        stats.get("records_mapped") == EXPECTED_USERS,
        str(stats.get("records_mapped")),
    )

    accounts = all_rows(f"/api/sources/{source_id}/accounts")
    check.ok("64 accounts listed", len(accounts) == EXPECTED_USERS, str(len(accounts)))
    inactive = [a for a in accounts if a.get("is_active") is False]
    check.ok(
        "4 inactive accounts (SCIM active=false)",
        len(inactive) == EXPECTED_INACTIVE,
        str(len(inactive)),
    )
    by_native = {a["native_id"]: a for a in accounts}
    # Spec: work -> primary -> any (brief §SCIM mapping), so the home-only user keeps that
    # address; the user with no emails at all gets None instead of an invented one.
    check.ok(
        "home-only email falls back to the one address on record",
        by_native.get("user-012", {}).get("email") == "home12@example.com",
        str(by_native.get("user-012", {}).get("email")),
    )
    no_email = [a for a in accounts if not a.get("email")]
    check.ok(
        "the user with no email at all maps to None (never invented)",
        len(no_email) == 1 and no_email[0]["native_id"] == "user-029",
        str([a["native_id"] for a in no_email]),
    )
    check.ok(
        "user groups[] -> scim:group:* membership on the account",
        by_native.get("user-001", {}).get("entitlements") == ["scim:group:Engineering"],
        str(by_native.get("user-001", {}).get("entitlements")),
    )
    check.ok(
        "display name from name.formatted",
        by_native.get("user-002", {}).get("display_name") == "Grace Hopper",
        str(by_native.get("user-002", {}).get("display_name")),
    )

    entitlements = all_rows(f"/api/entitlements?source_id={source_id}")
    names = sorted(e["name"] for e in entitlements)
    check.ok(
        "8 scim:group:* entitlements",
        names
        == sorted(
            f"scim:group:{g}"
            for g in [
                "Engineering",
                "Ops",
                "Finance",
                "People",
                "Sales",
                "Support",
                "Security",
                "Contractors",
            ]
        ),
        str(names),
    )
    check.ok(
        "all entitlements are groups",
        all(e.get("entitlement_type") == "group" for e in entitlements),
    )
    check.ok(
        "no group is privileged by default", not any(e.get("is_privileged") for e in entitlements)
    )
    security = next(e for e in entitlements if e["name"] == "scim:group:Security")
    check.ok(
        "group member count recorded",
        security.get("attributes", {}).get("member_count") == 8,
        str(security.get("attributes")),
    )

    # --- 4. Privileged is a manual, admin-only decision that survives syncs ---------------
    print("[4] Privileged only by manual override (admin-only), survives the next sync")
    status, _ = request("PUT", f"/api/entitlements/{security['id']}", {"is_privileged": True})
    check.ok("admin can mark a group privileged", status == 200, f"HTTP {status}")
    status, reviewer = request(
        "POST", "/api/users", {"username": REVIEWER[0], "password": REVIEWER[1], "role": "reviewer"}
    )
    check.ok("admin creates a reviewer for the RBAC leg", status == 201, f"HTTP {status}")
    reviewer_id = (reviewer or {}).get("id")
    login(*REVIEWER)
    status, _ = request("PUT", f"/api/entitlements/{security['id']}", {"is_privileged": False})
    check.ok("reviewer cannot change the privileged flag (403)", status == 403, f"HTTP {status}")
    status, _ = request("POST", f"/api/sources/{source_id}/sync")
    check.ok("reviewer cannot trigger a sync (403)", status == 403, f"HTTP {status}")
    login()
    run = sync_and_wait(source_id)
    check.ok("second sync succeeded", run.get("status") == "success", str(run.get("error")))
    check.ok(
        "second sync updated, did not duplicate",
        run["stats"].get("accounts_updated") == EXPECTED_USERS
        and run["stats"].get("accounts_created") == 0,
        str({k: run["stats"].get(k) for k in ("accounts_created", "accounts_updated")}),
    )
    status, refreshed = request("GET", f"/api/entitlements/{security['id']}")
    check.ok("manual privileged override survives the sync", refreshed.get("is_privileged") is True)
    status, others = request("GET", f"/api/entitlements?source_id={source_id}&privileged=true")
    check.ok(
        "exactly one privileged entitlement",
        (others or {}).get("total") == 1,
        str((others or {}).get("total")),
    )

    # --- 5. Deletion guard ----------------------------------------------------------------
    print("[5] Deletion guard: a shrinking directory never deletes silently")
    status, body = request("POST", "/admin/remove/user-001", base=SCIM_BASE)
    check.ok(
        "user-001 removed from the directory",
        status == 200 and body.get("remaining") == EXPECTED_USERS - 1,
        f"HTTP {status} {body}",
    )
    status, _ = request("PUT", f"/api/sources/{source_id}", {"delete_guard_percent": 1})
    check.ok("delete guard tightened to 1 %", status == 200, f"HTTP {status}")
    run = sync_and_wait(source_id)
    check.ok(
        "sync with 1/64 missing fails under a 1 % guard",
        run.get("status") == "failed",
        str(run.get("status")),
    )
    check.ok(
        "error names the deletion guard",
        "Deletion guard tripped" in str(run.get("error")),
        str(run.get("error"))[:100],
    )
    accounts = all_rows(f"/api/sources/{source_id}/accounts")
    check.ok(
        "nothing was applied on the failed run",
        len(accounts) == EXPECTED_USERS and by_native["user-001"]["is_active"] is not False,
        str(len(accounts)),
    )
    status, _ = request("PUT", f"/api/sources/{source_id}", {"delete_guard_percent": 10})
    run = sync_and_wait(source_id)
    check.ok(
        "sync at the default 10 % guard succeeds",
        run.get("status") == "success",
        str(run.get("error")),
    )
    check.ok(
        "1 account reported missing",
        run["stats"].get("accounts_missing") == 1,
        str(run["stats"].get("accounts_missing")),
    )
    accounts = all_rows(f"/api/sources/{source_id}/accounts")
    gone = next(a for a in accounts if a["native_id"] == "user-001")
    check.ok(
        "missing account deactivated, not deleted",
        len(accounts) == EXPECTED_USERS and gone.get("is_active") is False,
        f"{len(accounts)} rows, active={gone.get('is_active')}",
    )

    # --- 6. Audit + cleanup -------------------------------------------------------------
    print("[6] Audit and cleanup")
    status, audit = request("GET", "/api/audit?action=sync.run&limit=200")
    sync_runs = [
        row
        for row in (audit or {}).get("items", [])
        if (row.get("details") or {}).get("source_name") == SOURCE_NAME
        and str(row.get("entity_id")) in {str(run_id) for run_id in RUN_IDS}
    ]
    check.ok(
        "every sync run is audited with its stats (never the secret)",
        len(sync_runs) >= 3
        and all((row.get("details") or {}).get("stats") is not None for row in sync_runs)
        and TOKEN not in json.dumps(sync_runs),
        f"{len(sync_runs)} sync.run rows for this source instance",
    )
    status, audit = request("GET", "/api/audit?entity_type=entitlement&limit=200")
    flagged = [
        row
        for row in (audit or {}).get("items", [])
        if str(row.get("entity_id")) == str(security["id"])
        and (row.get("details") or {}).get("changes", {}).get("is_privileged") is True
    ]
    check.ok("the privileged override is audited", len(flagged) >= 1, str(len(flagged)))
    status, _ = request("DELETE", f"/api/sources/{source_id}")
    check.ok("source deleted on the way out", status == 204, f"HTTP {status}")
    status, _ = request("DELETE", f"/api/users/{reviewer_id}")
    check.ok("reviewer removed on the way out", status == 204, f"HTTP {status}")

    print()
    print(f"SCIM smoke passed: {check.passed} checks")


if __name__ == "__main__":
    main()
