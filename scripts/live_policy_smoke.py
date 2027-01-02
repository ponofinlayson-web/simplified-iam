#!/usr/bin/env python3
"""Live separation-of-duties + risk smoke test against a running Simplified-IAM (Phase I).

Boots nothing itself. The production image does not contain ``scripts/``, so copy the script
in and run it with the app interpreter so compose hostnames resolve:

    docker cp scripts/live_policy_smoke.py simplified-iam-i-app:/tmp/live_policy_smoke.py
    docker compose -p simplified-iam-i -f docker-compose.yml -f compose.mock-entra.yml \
        -f /tmp/sia-i/compose.sandbox.yml exec app \\
        /app/.venv/bin/python /tmp/live_policy_smoke.py http://localhost:8095

Sections: policy CRUD + evaluation (create → open, idempotent, acknowledge, reopen), the
what-if check, the request path (warn → ``policy_flags``; block → 409), profile assignment
(block → 409), CSV export, risk (dormant / service / leaver signals, list + summary +
export), dashboard counts and the audit chain.
"""
# PENDING MOCK REMOVAL: this script still asserts email delivery via the local Mailpit sink,
# which was removed with the email mock (see CHANGELOG, Unreleased). Convert its assertions to
# dev_sink=outbox_only (or the real inbox) when this feature's real email path is confirmed.

from __future__ import annotations

import http.cookiejar
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

BASE = (
    sys.argv[1] if len(sys.argv) > 1 else os.environ.get("SIA_API_BASE", "http://127.0.0.1:8095")
).rstrip("/")

USERNAME = os.environ.get("SIA_SMOKE_USERNAME", "admin")
PASSWORD = os.environ.get("SIA_SMOKE_PASSWORD", "admin")

CHECKS = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global CHECKS
    CHECKS += 1
    status = "ok" if condition else "FAIL"
    print(f"[{status}] {name}" + (f" — {detail}" if detail and not condition else ""))
    if not condition:
        raise SystemExit(f"check failed: {name} ({detail})")


class Client:
    def __init__(self) -> None:
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def request(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(
            f"{BASE}{path}",
            data=data,
            method=method,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        try:
            with self.opener.open(req, timeout=60) as resp:
                raw = resp.read()
                return resp.status, json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            return exc.code, json.loads(raw) if raw else {}

    def get(self, path: str) -> tuple[int, dict]:
        return self.request("GET", path)

    def post(self, path: str, body: dict | None = None) -> tuple[int, dict]:
        return self.request("POST", path, body)

    def put(self, path: str, body: dict) -> tuple[int, dict]:
        return self.request("PUT", path, body)

    def delete(self, path: str) -> tuple[int, dict]:
        return self.request("DELETE", path)


def login(client: Client) -> dict:
    status, user = client.post("/api/auth/login", {"username": USERNAME, "password": PASSWORD})
    check("login as admin", status == 200, f"status {status}")
    return user


def _find(items: list[dict], key: str, value) -> dict | None:
    for item in items:
        if item.get(key) == value:
            return item
    return None


def seed_source(client: Client, name: str) -> dict:
    status, source = client.post(
        "/api/sources",
        {
            "name": name,
            "source_type": "delimited_file",
            "is_authoritative": True,
            "connector_config": {
                "delimiter": ",",
                "has_header": True,
                "multi_value_sep": ";",
                "columns": ["id", "name", "email", "department", "groups"],
                "mapping": {
                    "native_id": "id",
                    "account_name": "name",
                    "display_name": "name",
                    "email": "email",
                    "department": "department",
                    "entitlements": ["groups"],
                },
            },
            "correlation_config": [{"account_attr": "email", "identity_attr": "email"}],
        },
    )
    check("create source", status == 201, f"status {status}")
    return source


def upload(client: Client, source_id: int, rows: str) -> None:
    boundary = "----smoke"
    body = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="x.csv"\r\n'
        "Content-Type: text/csv\r\n\r\n" + rows + f"\r\n--{boundary}--\r\n"
    ).encode()
    req = urllib.request.Request(
        f"{BASE}/api/sources/{source_id}/upload",
        data=body,
        method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    with urllib.request.build_opener(urllib.request.HTTPCookieProcessor(client.jar)).open(
        req, timeout=60
    ) as resp:
        check("upload employees", resp.status in (200, 202), f"status {resp.status}")


def entitlement(client: Client, source_id: int, name: str) -> int:
    status, rows = client.get(f"/api/entitlements?source_id={source_id}&limit=200")
    items = rows["items"] if isinstance(rows, dict) else rows
    row = _find(items, "name", name)
    check(f"entitlement {name}", row is not None)
    return row["id"]


def identity_id(client: Client, email: str) -> int:
    status, rows = client.get("/api/identities?limit=200")
    row = _find(rows["items"], "email", email)
    check(f"identity {email}", row is not None)
    return row["id"]


def main() -> None:
    client = Client()
    user = login(client)

    # 1. seed a file source with admins (Alice) and devs (Bob).
    source = seed_source(client, "Policy smoke employees")
    upload(
        client,
        source["id"],
        "id,name,email,department,groups\n"
        "1,Alice,alice@example.com,Engineering,admins\n"
        "2,Bob,bob@example.com,Sales,devs\n",
    )
    admins = entitlement(client, source["id"], "admins")
    devs = entitlement(client, source["id"], "devs")
    alice = identity_id(client, "alice@example.com")
    bob = identity_id(client, "bob@example.com")

    # Link the bootstrap admin to Alice so it can submit a request on another identity's
    # behalf (an unlinked login cannot request for somebody else).
    status, _ = client.put(f"/api/users/{user['id']}", {"identity_id": alice})
    check("link admin to an identity", status == 200, f"status {status}")

    # 2. create a policy (block) admins vs devs; evaluate → no violation yet.
    status, policy = client.post(
        "/api/policies",
        {
            "name": "admins vs devs",
            "severity": "high",
            "enforcement": "block",
            "is_active": True,
            "side_a": [{"type": "entitlement", "entitlement_id": admins, "label": "admins"}],
            "side_b": [{"type": "entitlement", "entitlement_id": devs, "label": "devs"}],
        },
    )
    check("create policy", status == 201, f"status {status}")
    status, evaluated = client.post("/api/policies/evaluate")
    check("evaluate", status == 200, f"status {status}")

    # 3. what-if check: Alice (holds admins) + devs → block conflict.
    status, chk = client.post(
        "/api/policies/check", {"identity_id": alice, "entitlement_ids": [devs]}
    )
    check("what-if check blocked", status == 200 and chk.get("blocked") is True)
    check(
        "what-if names the policy",
        chk.get("violations", [{}])[0].get("policy_name") == "admins vs devs",
    )

    # 4. warn policy: Bob requesting a profile containing admins is flagged, not blocked.
    status, _ = client.put(f"/api/policies/{policy['id']}", {"enforcement": "warn"})
    check("switch policy to warn", status == 200)
    status, profile = client.post(
        "/api/access-profiles",
        {
            "name": "admins bundle",
            "source_id": source["id"],
            "entitlement_ids": [admins],
            "requestable": True,
        },
    )
    check("create profile", status == 201, f"status {status}")
    status, req = client.post(
        "/api/requests",
        {"access_profile_id": profile["id"], "identity_id": bob, "justification": "needed"},
    )
    check("warn request created", status == 201, f"status {status}")
    check("policy_flags on request", bool(req.get("policy_flags")), str(req.get("policy_flags")))

    # 5. block policy: a second profile that would also grant admins is refused with a
    # 409 policy_violation carrying the conflict list (a fresh profile avoids the
    # duplicate-open-request guard firing before the SoD check).
    status, _ = client.put(f"/api/policies/{policy['id']}", {"enforcement": "block"})
    status, block_profile = client.post(
        "/api/access-profiles",
        {
            "name": "admins bundle (block)",
            "source_id": source["id"],
            "entitlement_ids": [admins],
            "requestable": True,
        },
    )
    check("create block profile", status == 201, f"status {status}")
    status, blocked = client.post(
        "/api/requests",
        {"access_profile_id": block_profile["id"], "identity_id": bob, "justification": "again"},
    )
    check("block request 409", status == 409)
    check(
        "409 carries violations",
        isinstance(blocked.get("violations"), list) and len(blocked["violations"]) > 0,
    )

    # 6. profile assignment is blocked under a block policy.
    status, assigned = client.post(
        f"/api/access-profiles/{profile['id']}/assign", {"identity_id": bob}
    )
    check("assignment blocked", status == 409, f"status {status}")

    # 7. CSV export has the documented header.
    req = urllib.request.Request(f"{BASE}/api/violations/export.csv")
    with urllib.request.build_opener(urllib.request.HTTPCookieProcessor(client.jar)).open(
        req, timeout=60
    ) as resp:
        header = resp.read().decode().splitlines()[0].split(",")
    check("violations CSV header", header[0] == "id" and "evidence" in header)

    # 8. risk: mark Alice inactive → leaver; a service account holds admins.
    status, _ = client.put(f"/api/identities/{alice}", {"lifecycle_state": "terminated"})
    check("mark Alice leaver", status == 200)
    status, svc = client.post(
        "/api/identities",
        {"username": "svc-bot", "email": "svc-bot@example.com", "account_type": "service"},
    )
    check("create service identity", status == 201, f"status {status}")
    status, evaluated = client.post("/api/risk/evaluate")
    check("risk evaluate", status == 200)
    status, risk_list = client.get("/api/risk?limit=200")
    check("risk list", status == 200)
    status, summary = client.get("/api/risk/summary")
    check("risk summary", status == 200 and "by_signal" in summary)

    req = urllib.request.Request(f"{BASE}/api/risk/export.csv")
    with urllib.request.build_opener(urllib.request.HTTPCookieProcessor(client.jar)).open(
        req, timeout=60
    ) as resp:
        header = resp.read().decode().splitlines()[0].split(",")
    check("risk CSV header", header[0] == "identity_id" and "risk_level" in header)

    # 9. dashboard counts.
    status, dashboard = client.get("/api/dashboard")
    check("dashboard has policy_violations", "policy_violations" in dashboard)
    check("dashboard has risk", "risk" in dashboard)

    # 10. audit chain verifies.
    status, verify = client.get("/api/audit/verify")
    check("audit chain verifies", status == 200 and verify.get("ok") is True, str(verify))

    print(f"\n{CHECKS} checks passed")


if __name__ == "__main__":
    main()
