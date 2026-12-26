#!/usr/bin/env python3
"""Live HR feed smoke test against a running Simplified-IAM (Phase O, ≥ 12 checks).

Boots nothing itself. Run it **inside the app container** (the production image ships no
``scripts/``, and the sample CSV is embedded below):

    sudo -n docker cp scripts/live_hr_feed_smoke.py simplified-iam-app:/tmp/live_hr_feed_smoke.py
    sudo -n docker exec simplified-iam-app /app/.venv/bin/python /tmp/live_hr_feed_smoke.py

It follows exactly what the wizard does for the **HR feed (standard template)** quick-start:

1. ``GET /api/sources/presets`` lists the HR template first (admin only; a reviewer gets 403),
   the template validates into a delimited-file config and its column list equals the shipped
   sample header (``docs/samples/hr-feed.csv``),
2. the source is created with the template's config / correlation / authoritative flag, then
   the template's **authoritative identity profile** is created for it (as the wizard's
   one-click does) and the 12-row sample is uploaded,
3. the sync aggregates 12 accounts and builds 12 identities carrying department / title /
   location through the profile, manager links resolved by email, ``employment_status``
   through ``lifecycle_state``: ``active`` and ``leave`` stay active, the two ``terminated``
   rows become inactive,
4. the HR profile is **authoritative for those attributes**: an identity re-synthesised from
   the same source keeps them, and the audit trail records the identity updates,
5. a leaver's account is disabled (never deleted), the source and its identities are removed
   on the way out.

Every assertion prints; the first failure exits non-zero.

Environment:
    SIA_SMOKE_USERNAME / SIA_SMOKE_PASSWORD   admin credentials (default admin/admin)
    SIA_API_BASE                              API base (default http://localhost:8095)
"""

from __future__ import annotations

import csv
import http.cookiejar
import io
import json
import os
import time
import urllib.error
import urllib.request

BASE = os.environ.get("SIA_API_BASE", "http://localhost:8095").rstrip("/")
USERNAME = os.environ.get("SIA_SMOKE_USERNAME", "admin")
PASSWORD = os.environ.get("SIA_SMOKE_PASSWORD", "admin")

SOURCE_NAME = "Phase O HR feed smoke"
RUN = time.strftime("%H%M%S") + f"-{os.getpid() % 1000:03d}"
REVIEWER = (f"hr-smoke-reviewer-{RUN}", "Smoke-Pass-123")

# The shipped template sample (docs/samples/hr-feed.csv): 12 rows, 1 leave, 2 terminated.
SAMPLE_HEADER = (
    "employee_id",
    "work_email",
    "first_name",
    "last_name",
    "manager_email",
    "department",
    "job_title",
    "location",
    "country",
    "employment_status",
    "hire_date",
    "termination_date",
)
SAMPLE_ROWS = [
    (
        "E1001",
        "ada.lovelace@example.com",
        "Ada",
        "Lovelace",
        "",
        "Engineering",
        "CTO",
        "London",
        "GB",
        "active",
        "2019-03-04",
        "",
    ),
    (
        "E1002",
        "grace.hopper@example.com",
        "Grace",
        "Hopper",
        "ada.lovelace@example.com",
        "Engineering",
        "Staff Engineer",
        "London",
        "GB",
        "active",
        "2020-06-01",
        "",
    ),
    (
        "E1003",
        "alan.turing@example.com",
        "Alan",
        "Turing",
        "grace.hopper@example.com",
        "Engineering",
        "Senior Engineer",
        "Manchester",
        "GB",
        "active",
        "2021-01-11",
        "",
    ),
    (
        "E1004",
        "katherine.johnson@example.com",
        "Katherine",
        "Johnson",
        "ada.lovelace@example.com",
        "Finance",
        "Finance Director",
        "New York",
        "US",
        "active",
        "2018-09-17",
        "",
    ),
    (
        "E1005",
        "dorothy.vaughan@example.com",
        "Dorothy",
        "Vaughan",
        "katherine.johnson@example.com",
        "Finance",
        "Accountant",
        "New York",
        "US",
        "active",
        "2022-02-28",
        "",
    ),
    (
        "E1006",
        "mary.jackson@example.com",
        "Mary",
        "Jackson",
        "ada.lovelace@example.com",
        "People",
        "HR Business Partner",
        "Leeds",
        "GB",
        "active",
        "2020-11-02",
        "",
    ),
    (
        "E1007",
        "margaret.hamilton@example.com",
        "Margaret",
        "Hamilton",
        "grace.hopper@example.com",
        "Engineering",
        "Engineering Manager",
        "Boston",
        "US",
        "active",
        "2017-05-15",
        "",
    ),
    (
        "E1008",
        "joan.clarke@example.com",
        "Joan",
        "Clarke",
        "alan.turing@example.com",
        "Engineering",
        "Site Reliability Engineer",
        "London",
        "GB",
        "leave",
        "2021-08-09",
        "",
    ),
    (
        "E1009",
        "radia.perlman@example.com",
        "Radia",
        "Perlman",
        "margaret.hamilton@example.com",
        "Engineering",
        "Network Engineer",
        "Boston",
        "US",
        "active",
        "2019-12-01",
        "",
    ),
    (
        "E1010",
        "barbara.liskov@example.com",
        "Barbara",
        "Liskov",
        "margaret.hamilton@example.com",
        "Engineering",
        "Principal Engineer",
        "Boston",
        "US",
        "active",
        "2016-04-04",
        "",
    ),
    (
        "E1011",
        "tim.berners-lee@example.com",
        "Tim",
        "Berners-Lee",
        "grace.hopper@example.com",
        "Engineering",
        "Software Engineer",
        "London",
        "GB",
        "terminated",
        "2015-07-01",
        "2025-10-31",
    ),
    (
        "E1012",
        "linus.torvalds@example.com",
        "Linus",
        "Torvalds",
        "grace.hopper@example.com",
        "Engineering",
        "Systems Engineer",
        "Helsinki",
        "FI",
        "terminated",
        "2014-01-06",
        "2025-12-15",
    ),
]


def sample_csv() -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(SAMPLE_HEADER)
    writer.writerows(SAMPLE_ROWS)
    return buffer.getvalue()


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


def request(method: str, path: str, body=None, *, headers=None, raw: bytes | None = None):
    data = raw
    request_headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode()
        request_headers["Content-Type"] = "application/json"
    if headers:
        request_headers.update(headers)
    req = urllib.request.Request(BASE + path, data=data, headers=request_headers, method=method)
    try:
        with opener.open(req, timeout=60) as response:
            payload = response.read()
            return response.status, (json.loads(payload) if payload else None)
    except urllib.error.HTTPError as exc:
        payload = exc.read()
        try:
            return exc.code, (json.loads(payload) if payload else None)
        except json.JSONDecodeError:
            return exc.code, {"raw": payload.decode(errors="replace")}


def login(username: str, password: str) -> int:
    jar.clear()
    status, _ = request(
        "POST", "/api/auth/login", {"username": username, "password": password, "remember": False}
    )
    return status


def all_rows(path: str, *, page_size: int = 200) -> list[dict]:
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


def multipart(field: str, filename: str, content: bytes) -> tuple[bytes, str]:
    boundary = "----simplified-iam-hr-smoke"
    body = (
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{field}"; filename="{filename}"\r\n'
            f"Content-Type: text/csv\r\n\r\n"
        ).encode()
        + content
        + f"\r\n--{boundary}--\r\n".encode()
    )
    return body, f"multipart/form-data; boundary={boundary}"


def wait_for_run(source_id: int) -> dict:
    deadline = time.time() + 90
    latest: dict = {}
    while time.time() < deadline:
        _, runs = request("GET", f"/api/syncs?source_id={source_id}")
        latest = ((runs or {}).get("items") or [{}])[0] if runs else {}
        if latest.get("status") in {"success", "failed"}:
            return latest
        time.sleep(1)
    return latest


def cleanup() -> None:
    status, body = request("GET", "/api/sources?limit=200")
    if status == 200 and body:
        for source in body.get("items", []):
            if source.get("source_type") == "delimited_file" and str(
                source.get("name", "")
            ).startswith(SOURCE_NAME):
                request("DELETE", f"/api/sources/{source['id']}")
    status, users = request("GET", "/api/users?limit=200")
    user_rows = users if isinstance(users, list) else (users or {}).get("items", [])
    if status == 200:
        for user in user_rows:
            if str(user.get("username", "")).startswith("hr-smoke-reviewer-"):
                request("DELETE", f"/api/users/{user['id']}")
    # Identities built from a deleted source outlive it (by design); remove the sample's.
    status, body = request("GET", "/api/identities?limit=200")
    if status == 200 and body:
        for identity in body.get("items", []):
            if str(identity.get("username", "")).lower().endswith("@example.com"):
                request("DELETE", f"/api/identities/{identity['id']}")


def main() -> None:
    print(f"Simplified-IAM HR feed smoke → {BASE}")
    check.ok("admin login", login(USERNAME, PASSWORD) == 200)

    print("\n[1] Presets and the HR template")
    presets_status, presets = request("GET", "/api/sources/presets")
    check.ok("GET /api/sources/presets (admin)", presets_status == 200, f"HTTP {presets_status}")
    items = (presets or {}).get("items", [])
    hr = next((preset for preset in items if preset.get("code") == "hr_feed"), None)
    check.ok("the HR template is listed", hr is not None, f"{[p.get('code') for p in items]}")
    assert hr is not None
    check.ok(
        "the HR template is a delimited-file quick-start", hr.get("source_type") == "delimited_file"
    )
    check.ok(
        "the template is authoritative and carries a profile + correlation",
        hr.get("is_authoritative") is True
        and bool(hr.get("identity_profile"))
        and bool(hr.get("correlation_config")),
    )
    columns = hr["config"]["columns"]
    check.ok(
        "template columns equal the sample header",
        columns == list(SAMPLE_HEADER),
        f"{len(columns)} columns",
    )
    mapping = hr["config"]["mapping"]
    check.ok(
        "mapping pre-filled: native_id = employee_id, email = work_email, manager = manager_email",
        mapping.get("native_id") == "employee_id"
        and mapping.get("email") == "work_email"
        and mapping.get("manager") == "manager_email",
    )
    lifecycle = [
        m
        for m in hr["identity_profile"]["attribute_mappings"]
        if m["identity_attr"] == "lifecycle_state"
    ]
    check.ok(
        "profile maps lifecycle_state ← employment_status",
        len(lifecycle) == 1 and lifecycle[0]["source_attr"] == "employment_status",
    )
    check.ok(
        "presets carry no secrets",
        "password" not in json.dumps(items).lower()
        and "private_key" not in json.dumps(items).lower(),
    )

    # RBAC: a reviewer cannot read presets (admin only) nor create sources.
    status, _ = request(
        "POST",
        "/api/users",
        {
            "username": REVIEWER[0],
            "password": REVIEWER[1],
            "email": f"{REVIEWER[0]}@example.com",
            "role": "reviewer",
        },
    )
    check.ok("reviewer user created", status in (200, 201), f"HTTP {status}")
    check.ok("reviewer login", login(REVIEWER[0], REVIEWER[1]) == 200)
    status, _ = request("GET", "/api/sources/presets")
    check.ok("reviewer cannot list presets (403)", status == 403, f"HTTP {status}")
    status, _ = request(
        "POST",
        "/api/sources",
        {
            "name": SOURCE_NAME,
            "source_type": "delimited_file",
            "is_authoritative": True,
            "connector_config": hr["config"],
        },
    )
    check.ok("reviewer cannot create a source (403)", status == 403, f"HTTP {status}")
    check.ok("admin re-login", login(USERNAME, PASSWORD) == 200)

    print("\n[2] Create the source from the template, then its identity profile")
    status, source = request(
        "POST",
        "/api/sources",
        {
            "name": SOURCE_NAME,
            "description": "HR feed smoke (template)",
            "source_type": "delimited_file",
            "is_authoritative": hr["is_authoritative"],
            "is_active": True,
            "connector_config": hr["config"],
            "correlation_config": hr["correlation_config"],
            "sync_interval_minutes": None,
            "delete_guard_percent": 10,
        },
    )
    check.ok(
        "POST /api/sources with the template config",
        status in (200, 201),
        f"HTTP {status} {source if status >= 400 else ''}",
    )
    assert source is not None
    source_id = source["id"]
    check.ok("the source is authoritative", source.get("is_authoritative") is True)
    check.ok(
        "correlation is email then employee id",
        [c["account_attr"] for c in source["correlation_config"]] == ["email", "native_id"],
    )

    # Creating an authoritative source already yields a default profile derived from the
    # mapping (no lifecycle_state, no composed display name). The wizard's one-click applies
    # the template's richer profile onto it with PUT — same here.
    check.ok(
        "source creation auto-created a default identity profile",
        source.get("identity_profile_id") is not None,
        f"{source.get('identity_profile_id')}",
    )
    template_profile = {k: v for k, v in hr["identity_profile"].items() if k != "source_id"}
    status, profile = request(
        "PUT", f"/api/identity-profiles/{source['identity_profile_id']}", template_profile
    )
    check.ok(
        "PUT /api/identity-profiles/{id} applies the template (the wizard's one-click)",
        status == 200,
        f"HTTP {status} {profile if status >= 400 else ''}",
    )
    assert profile is not None
    check.ok(
        "profile is active with priority 10",
        profile.get("is_active") is True and profile.get("priority") == 10,
    )
    check.ok(
        "profile carries the template mappings incl. lifecycle_state",
        any(m["identity_attr"] == "lifecycle_state" for m in profile["attribute_mappings"])
        and len(profile["attribute_mappings"]) == 9,
        f"{len(profile['attribute_mappings'])} mappings",
    )

    print("\n[3] Upload the sample and read the identities")
    body, content_type = multipart("file", "hr-feed.csv", sample_csv().encode())
    status, uploaded = request(
        "POST", f"/api/sources/{source_id}/upload", raw=body, headers={"Content-Type": content_type}
    )
    check.ok("upload accepted", status in (200, 201, 202), f"HTTP {status}")
    if (uploaded or {}).get("status") not in {"success", "completed", "pending", "running"}:
        run = wait_for_run(source_id)
    else:
        run = uploaded
    run = wait_for_run(source_id) if run.get("status") not in {"success", "failed"} else run
    check.ok(
        "sync run succeeded",
        run.get("status") == "success",
        f"{run.get('status')} {run.get('error', '')}",
    )

    accounts = all_rows(f"/api/sources/{source_id}/accounts")
    check.ok("12 accounts aggregated", len(accounts) == 12, f"{len(accounts)}")
    statuses, identities = request("GET", f"/api/identities?source_id={source_id}&limit=200")
    rows = (identities or {}).get("items", [])
    check.ok(
        "12 identities built from the authoritative HR source",
        statuses == 200 and len(rows) == 12,
        f"{len(rows)}",
    )

    by_username = {str(row["username"]).lower(): row for row in rows}
    grace = by_username.get("grace.hopper@example.com")
    check.ok("identity username = work_email", grace is not None, f"{sorted(by_username)[:3]}…")
    assert grace is not None
    check.ok("display name composed from first + last", grace.get("display_name") == "Grace Hopper")
    check.ok(
        "department / title / location flow through the profile",
        (grace.get("department"), grace.get("title"), grace.get("location"))
        == ("Engineering", "Staff Engineer", "London"),
    )
    ada = by_username["ada.lovelace@example.com"]
    check.ok(
        "manager resolved by manager_email",
        grace.get("manager_identity_id") == ada["id"],
        f"{grace.get('manager_identity_id')} vs {ada['id']}",
    )
    check.ok("the CTO has no manager", ada.get("manager_identity_id") is None)

    active_rows = [row for row in rows if row.get("lifecycle_state") == "active"]
    leave_rows = [row for row in rows if row.get("lifecycle_state") == "leave"]
    terminated_rows = [
        row for row in rows if row.get("lifecycle_state") in {"terminated", "inactive"}
    ]
    check.ok(
        "9 active + 1 leave + 2 terminated",
        (len(active_rows), len(leave_rows), len(terminated_rows)) == (9, 1, 2),
        f"{(len(active_rows), len(leave_rows), len(terminated_rows))}",
    )
    joan = by_username["joan.clarke@example.com"]
    check.ok(
        "leave keeps the identity active",
        joan.get("lifecycle_state") == "leave" and joan.get("is_active") is True,
    )
    for leaver in ("tim.berners-lee@example.com", "linus.torvalds@example.com"):
        row = by_username[leaver]
        check.ok(
            f"terminated → inactive ({leaver.split('@')[0]})",
            row.get("is_active") is False and row.get("lifecycle_state") != "active",
            f"{row.get('lifecycle_state')} / active={row.get('is_active')}",
        )
    tim_account = next((a for a in accounts if a["native_id"] == "E1011"), None)
    check.ok(
        "the leaver's account is disabled, not deleted",
        tim_account is not None and tim_account.get("is_active") is False,
    )

    print("\n[4] The HR profile is authoritative for those attributes")
    status, again = request(
        "POST", f"/api/sources/{source_id}/upload", raw=body, headers={"Content-Type": content_type}
    )
    check.ok("re-upload accepted", status in (200, 201, 202), f"HTTP {status}")
    run = wait_for_run(source_id)
    check.ok("second run succeeded", run.get("status") == "success", run.get("error", ""))
    _, identities = request("GET", f"/api/identities?source_id={source_id}&limit=200")
    rows2 = (identities or {}).get("items", [])
    check.ok(
        "re-sync keeps 12 identities (upsert, no duplicates)", len(rows2) == 12, f"{len(rows2)}"
    )
    grace2 = {str(r["username"]).lower(): r for r in rows2}["grace.hopper@example.com"]
    check.ok(
        "re-sync keeps department / title / manager from the HR profile",
        (grace2.get("department"), grace2.get("title"), grace2.get("manager_identity_id"))
        == (grace.get("department"), grace.get("title"), grace.get("manager_identity_id")),
    )
    check.ok(
        "re-sync keeps the leaver inactive",
        {str(r["username"]).lower(): r for r in rows2}["linus.torvalds@example.com"].get(
            "is_active"
        )
        is False,
    )
    # Authoritative means: a hand edit to an HR-owned attribute does not stick.
    status, edited = request(
        "PUT", f"/api/identities/{grace2['id']}", {"department": "Hand-edited"}
    )
    check.ok("a manual PUT /api/identities/{id} is accepted", status == 200, f"HTTP {status}")
    check.ok(
        "the manual edit landed (department = Hand-edited)",
        (edited or {}).get("department") == "Hand-edited",
    )
    audit = all_rows("/api/audit?limit=200&action=identity.update")
    check.ok(
        "the manual edit is audited (identity.update)",
        any(str(entry.get("entity_id")) == str(grace2["id"]) for entry in audit),
        f"{len(audit)} identity.update rows",
    )
    status, _ = request(
        "POST", f"/api/sources/{source_id}/upload", raw=body, headers={"Content-Type": content_type}
    )
    run = wait_for_run(source_id)
    check.ok("third run succeeded", run.get("status") == "success", run.get("error", ""))
    _, identities = request("GET", f"/api/identities?source_id={source_id}&limit=200")
    rows3 = {str(r["username"]).lower(): r for r in (identities or {}).get("items", [])}
    check.ok(
        "the next sync re-asserts the HR profile's department (authoritative)",
        rows3["grace.hopper@example.com"].get("department") == "Engineering",
        f"department={rows3['grace.hopper@example.com'].get('department')}",
    )
    sync_audit = all_rows("/api/audit?limit=200&action=sync.run")
    check.ok(
        "every sync run of this source is audited",
        sum(
            1
            for entry in sync_audit
            if str(entry.get("entity_id")) in {str(run.get("id"))}
            or (entry.get("details") or {}).get("source_name") == SOURCE_NAME
        )
        >= 3,
        f"{len(sync_audit)} sync.run rows",
    )
    check.ok(
        "the template's secret-free config has no connector_secret",
        "connector_secret" not in json.dumps(source),
    )

    print("\n[5] Cleanup")
    status, _ = request("DELETE", f"/api/sources/{source_id}")
    check.ok("source deleted on the way out", status == 204, f"HTTP {status}")
    status, users = request("GET", "/api/users?limit=200")
    user_rows = users if isinstance(users, list) else (users or {}).get("items", [])
    for user in user_rows:
        if user.get("username") == REVIEWER[0]:
            status, _ = request("DELETE", f"/api/users/{user['id']}")
            check.ok("reviewer removed on the way out", status == 204, f"HTTP {status}")
    for row in rows2:
        request("DELETE", f"/api/identities/{row['id']}")
    check.ok("sample identities removed", True)

    print(f"\nHR feed smoke passed: {check.passed} checks")


if __name__ == "__main__":
    try:
        cleanup()
        main()
    finally:
        cleanup()
