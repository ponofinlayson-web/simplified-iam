#!/usr/bin/env python3
"""Acceptance evidence for the deletion guard, correlation and audit tamper detection.

Runs against a live instance (default http://localhost:8095) and prints API responses:
  1. upload employees.csv (25 accounts); re-upload with 3 rows removed at guard=10%
     → run fails, nothing applied
  2. same 22-row file at guard=20% → 3 accounts flagged inactive
  3. correlation: upload a second (non-authoritative) source; alice+bob link to identities by
     email; carol@ (no such identity — the sample has cara@) and an external address stay
     uncorrelated and appear in the worklist
  4. audit: /verify ok, then tamper via direct SQLite (when the DB is local) → /verify fails

Usage: python3 scripts/acceptance_evidence.py [base_url] [sqlite_path]
Credentials default to the dev bootstrap admin/admin; override with SIA_SMOKE_USERNAME /
SIA_SMOKE_PASSWORD. Pass the SQLite path to include the tamper step.
"""

from __future__ import annotations

import http.cookiejar
import json
import os
import sqlite3
import sys
import urllib.error
import urllib.request
from pathlib import Path

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8095").rstrip("/")
DB_PATH = sys.argv[2] if len(sys.argv) > 2 else ""
SAMPLE = Path(__file__).resolve().parent.parent / "sample-data" / "employees.csv"
USERNAME = os.environ.get("SIA_SMOKE_USERNAME", "admin")
PASSWORD = os.environ.get("SIA_SMOKE_PASSWORD", "admin")

jar = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))


def call(
    method: str,
    path: str,
    body=None,
    raw: bytes | None = None,
    ctype: str | None = None,
):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    headers = {"Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if ctype:
        headers["Content-Type"] = ctype
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
    try:
        with opener.open(req, timeout=60) as resp:
            text = resp.read().decode()
            return resp.status, (json.loads(text) if text else None)
    except urllib.error.HTTPError as exc:
        text = exc.read().decode()
        try:
            return exc.code, json.loads(text)
        except json.JSONDecodeError:
            return exc.code, text


def multipart(filename: str, content: bytes) -> tuple[bytes, str]:
    b = "----sia-evidence"
    body = (
        (
            f"--{b}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            f"Content-Type: text/csv\r\n\r\n"
        ).encode()
        + content
        + f"\r\n--{b}--\r\n".encode()
    )
    return body, f"multipart/form-data; boundary={b}"


def show(label: str, status: int, payload) -> None:
    print(f"\n## {label}\n→ HTTP {status}\n{json.dumps(payload, indent=2, default=str)[:1200]}")


rows = SAMPLE.read_text().splitlines()
header, data = rows[0], rows[1:]
short22 = "\n".join([header, *data[:22]]) + "\n"
assert len(data) == 25 and len(short22.splitlines()) == 23

call("POST", "/api/auth/login", {"username": USERNAME, "password": PASSWORD})
call("POST", "/api/auth/logout")
call("POST", "/api/auth/login", {"username": USERNAME, "password": PASSWORD})

config = {
    "delimiter": ",",
    "has_header": True,
    "mapping": {
        "native_id": "id",
        "account_name": "email",
        "display_name": "name",
        "email": "email",
        "manager": "manager",
        "department": "department",
        "entitlements": ["groups"],
    },
}
status, src = call(
    "POST",
    "/api/sources",
    {
        "name": "Evidence HR feed",
        "source_type": "delimited_file",
        "is_authoritative": True,
        "connector_config": config,
        "correlation_config": [{"account_attr": "email", "identity_attr": "email"}],
        "delete_guard_percent": 10,
    },
)
sid = src["id"]
body, ctype = multipart("employees.csv", SAMPLE.read_bytes())
status, up = call("POST", f"/api/sources/{sid}/upload", raw=body, ctype=ctype)
show("1a. Full upload (25 accounts)", status, {k: up[k] for k in ("status", "stats")})

# 1b. 3 rows missing = 12% > 10% guard → must fail with no changes
body, ctype = multipart("employees-22.csv", short22.encode())
status, up = call("POST", f"/api/sources/{sid}/upload", raw=body, ctype=ctype)
show(
    "1b. Re-upload with 3 rows removed (guard 10%) → FAILED, nothing applied",
    status,
    up,
)
status, accs = call("GET", f"/api/sources/{sid}/accounts")
active = sum(1 for a in accs if a.get("is_active"))
print(f"→ accounts still present: {len(accs)}, active: {active} (unchanged = guard held)")

# 2. Raise the guard to 20% and re-run from the stored 22-row file → 3 flagged inactive
status, _ = call("PUT", f"/api/sources/{sid}", {"delete_guard_percent": 20})
body, ctype = multipart("employees-22.csv", short22.encode())
status, up = call("POST", f"/api/sources/{sid}/upload", raw=body, ctype=ctype)
show("2. Same 22-row file with guard 20% → success, 3 accounts missing", status, up)
status, accs = call("GET", f"/api/sources/{sid}/accounts")
inactive = [a for a in accs if not a.get("is_active")]
print(f"→ inactive accounts: {len(inactive)} → {[a['native_id'] for a in inactive]}")

# 3. Correlation: non-authoritative source with matching emails + one foreign email
adhoc = (
    "id,email,name,groups\n"
    + "\n".join(
        f"A{i},{email},AD User {i},domain-users"
        for i, email in enumerate(["alice@example.com", "bob@example.com", "carol@example.com"])
    )
    + "\nZ9,nobody@external.example,Ghost,domain-users\n"
)
status, src2 = call(
    "POST",
    "/api/sources",
    {
        "name": "Evidence AD (non-authoritative)",
        "source_type": "delimited_file",
        "is_authoritative": False,
        "connector_config": config,
        "correlation_config": [{"account_attr": "email", "identity_attr": "email"}],
    },
)
sid2 = src2["id"]
body, ctype = multipart("adhoc.csv", adhoc.encode())
status, up2 = call("POST", f"/api/sources/{sid2}/upload", raw=body, ctype=ctype)
show(
    "3a. Second source upload → accounts_linked by email",
    status,
    {k: up2[k] for k in ("status", "stats")},
)
status, uncorr = call("GET", f"/api/sources/{sid2}/uncorrelated")
print(f"→ uncorrelated worklist: {[(a['native_id'], a.get('account_name')) for a in uncorr]}")

# 4. Audit chain: verify OK, then tamper (only possible with a local SQLite file)
status, verify = call("GET", "/api/audit/verify")
show("4a. GET /api/audit/verify (before tamper)", status, verify)
if DB_PATH:
    con = sqlite3.connect(DB_PATH)
    cur = con.execute("SELECT id, actor FROM audit_entries ORDER BY id LIMIT 1")
    row = cur.fetchone()
    con.execute("UPDATE audit_entries SET actor='attacker' WHERE id=?", (row[0],))
    con.commit()
    con.close()
    print(f"\n→ tampered audit_entries.id={row[0]} actor {row[1]!r} → 'attacker' via SQLite")
    status, verify = call("GET", "/api/audit/verify")
    show("4b. GET /api/audit/verify (after tamper)", status, verify)
else:
    print("\n(no DB path given — tamper step skipped; see tests/test_audit_tamper.py)")

# cleanup
call("DELETE", f"/api/sources/{sid}")
call("DELETE", f"/api/sources/{sid2}")
print("\ncleanup done")
