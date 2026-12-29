#!/usr/bin/env python3
"""Live smoke proving more than one app process does no double work.

Stack: the postgres profile + ``compose.postgres-app.yml`` + ``compose.worker.yml`` with
``--scale app=2``. The dedicated ``worker`` runs the leased scheduler; the two ``app`` replicas
serve HTTP with their scheduler switched off. Run this inside the **worker** container (it is on
the compose network, so ``app`` resolves to both replicas and the shared Postgres is reachable):

    docker cp scripts/live_multiworker_smoke.py <worker>:/tmp/
    docker exec <worker> /app/.venv/bin/python /tmp/live_multiworker_smoke.py http://app:8095

Checks (>= 6): both app replicas healthy; one SyncRun per trigger (the worker's tick does not
duplicate it); pump from both URLs sends every outbox row exactly once; two simultaneous template
"Run now" calls produce exactly one run; the audit chain verifies; the worker holds a lease for
every scheduler job.
"""

from __future__ import annotations

import asyncio
import http.cookiejar
import json
import os
import socket
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://app:8095"
USERNAME = os.environ.get("SIA_SMOKE_USERNAME", "admin")
PASSWORD = os.environ.get("SIA_SMOKE_PASSWORD", "admin")
RUN = datetime.now(UTC).strftime("%H%M%S")

EXPECTED_JOBS = {
    "sync_due",
    "email_pump",
    "notification_scan",
    "templates_due",
    "reports_due",
    "cancel_stale_runs",
    "report_retention",
}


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


async def _run_db(fn):
    """Run an async DB helper, resetting the engine pool for the next event loop.

    asyncpg pools are bound to the loop that created them; ``asyncio.run`` starts a fresh loop on
    every call, so the pool must be disposed between runs or the next helper fails with a
    "Future attached to a different loop" error.
    """
    from app.db import engine

    try:
        return await fn()
    finally:
        await engine.dispose()


def _http(base: str):
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    def request(method: str, path: str, body=None, raw_text: bool = False):
        data = None
        headers = {"Accept": "application/json"}
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(base + path, data=data, method=method, headers=headers)
        try:
            with opener.open(req, timeout=120) as resp:
                text = resp.read().decode()
                if raw_text:
                    return resp.status, text
                return resp.status, (json.loads(text) if text else None)
        except urllib.error.HTTPError as exc:
            text = exc.read().decode()
            if raw_text:
                return exc.code, text
            try:
                return exc.code, (json.loads(text) if text else None)
            except json.JSONDecodeError:
                return exc.code, text

    return request


def _app_instances() -> list[str]:
    """Both ``app`` replica IPs, resolved from the compose service name."""
    host = BASE.split("//", 1)[1].split(":", 1)[0]
    _, _, infos = socket.gethostbyname_ex(host)
    return sorted(set(infos))


def main() -> None:
    # 1. both app replicas healthy
    instances = _app_instances()
    check.ok("two app replicas resolve", len(instances) == 2, f"ips={instances}")
    for ip in instances:
        request = _http(f"http://{ip}:8095")
        status, health = request("GET", "/api/health")
        check.ok(f"app {ip} healthy", status == 200, f"HTTP {status}")

    # Log in once against the first instance (the cookie jar is per-request here; log in per call
    # where auth is needed).
    request_a = _http(f"http://{instances[0]}:8095")
    request_b = _http(f"http://{instances[1]}:8095")

    # 2. one SyncRun per trigger: trigger on A, wait a scheduler tick, assert a single SyncRun.
    login = request_a("POST", "/api/auth/login", {"username": USERNAME, "password": PASSWORD})
    check.ok("admin login on A", login[0] == 200, f"HTTP {login[0]}")
    login_b = request_b("POST", "/api/auth/login", {"username": USERNAME, "password": PASSWORD})
    check.ok("admin login on B", login_b[0] == 200, f"HTTP {login_b[0]}")

    source = {
        "name": f"Multiworker smoke {RUN}",
        "description": "Created by scripts/live_multiworker_smoke.py",
        "source_type": "delimited_file",
        "is_authoritative": True,
        "connector_config": {
            "delimiter": ",",
            "has_header": True,
            "encoding": "utf-8",
            "mapping": {
                "native_id": "id",
                "account_name": "email",
                "display_name": "name",
                "email": "email",
                "manager": "manager",
                "department": "department",
                "entitlements": ["groups"],
            },
        },
        "correlation_config": [
            {"account_attr": "email", "identity_attr": "email", "ignore_case": True}
        ],
        "sync_interval_minutes": None,
        "delete_guard_percent": 10,
    }
    status, created = request_a("POST", "/api/sources", source)
    check.ok("create source on A", status == 201, f"id={created.get('id') if created else None}")
    source_id = created["id"]

    # Upload a small CSV so the sync has rows to process.
    from pathlib import Path

    sample = Path(__file__).resolve().parent.parent / "sample-data" / "employees.csv"
    boundary = "----mwjsmoke"
    body = (
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="employees.csv"\r\n'
            "Content-Type: text/csv\r\n\r\n"
        ).encode()
        + sample.read_bytes()
        + f"\r\n--{boundary}--\r\n".encode()
    )
    req = urllib.request.Request(
        f"http://{instances[0]}:8095/api/sources/{source_id}/upload",
        data=body,
        method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    jar_a = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar_a))
    # re-login so the upload is authenticated on this opener
    login_req = urllib.request.Request(
        f"http://{instances[0]}:8095/api/auth/login",
        data=json.dumps({"username": USERNAME, "password": PASSWORD}).encode(),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    opener.open(login_req).read()
    with opener.open(req, timeout=120) as resp:
        upload = json.loads(resp.read().decode())
    check.ok(
        "upload source file on A",
        upload.get("status") == "success",
        f"status={upload.get('status')}",
    )

    status, sync = request_a("POST", f"/api/sources/{source_id}/sync")
    check.ok(
        "trigger sync on A",
        status == 202 and sync.get("status") == "success",
        f"HTTP {status} status={sync.get('status')}",
    )

    # Count manual SyncRuns for this source (the worker's 30s tick must not duplicate it).
    time.sleep(35)  # let the worker's 30s tick fire at least once
    from sqlalchemy import text

    from app.db import SessionLocal

    async def _sync_run_count() -> int:
        async with SessionLocal() as session:
            return int(
                await session.scalar(
                    text(
                        "SELECT COUNT(*) FROM sync_runs "
                        "WHERE source_id = :sid AND trigger = 'manual'"
                    ),
                    {"sid": source_id},
                )
                or 0
            )

    count = asyncio.run(_run_db(_sync_run_count))
    check.ok("one SyncRun per trigger (tick did not duplicate)", count == 1, f"count={count}")

    # 3. pump from both URLs -> every outbox row sent once
    from app.models.email import EmailMessage

    async def _insert_outbox() -> int:
        async with SessionLocal() as session:
            row = EmailMessage(
                to=["multiworker@example.com"],
                cc=[],
                subject=f"Multiworker pump {RUN}",
                body_text="body",
                body_html=None,
                template_key="multiworker_smoke",
                context={},
                reference_type="multiworker_smoke",
                reference_id=RUN,
                status="pending",
                attempts=0,
            )
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return row.id

    asyncio.run(_run_db(_insert_outbox))
    status_a = request_a("POST", "/api/email/pump")[0]
    status_b = request_b("POST", "/api/email/pump")[0]
    check.ok(
        "pump from both URLs",
        status_a == 200 and status_b == 200,
        f"A={status_a} B={status_b}",
    )

    async def _outbox_status() -> tuple[int, int]:
        async with SessionLocal() as session:
            sent = int(
                await session.scalar(
                    text(
                        "SELECT COUNT(*) FROM email_messages "
                        "WHERE reference_id = :rid AND status = 'sent'"
                    ),
                    {"rid": RUN},
                )
                or 0
            )
            total = int(
                await session.scalar(
                    text("SELECT COUNT(*) FROM email_messages WHERE reference_id = :rid"),
                    {"rid": RUN},
                )
                or 0
            )
            return sent, total

    sent, total = asyncio.run(_run_db(_outbox_status))
    check.ok(
        "outbox row delivered exactly once",
        total == 1 and sent == 1,
        f"sent={sent} total={total}",
    )

    # 4. two simultaneous template "Run now" -> exactly one run
    status, identities = request_a("GET", "/api/identities?limit=1")
    reviewer_id = identities["items"][0]["id"] if identities.get("items") else None
    status, template = request_a(
        "POST",
        "/api/campaign-templates",
        {
            "name": f"Multiworker template {RUN}",
            "description": "Created by scripts/live_multiworker_smoke.py",
            "scope": {"all_sources": True},
            "reviewer_mode": "fixed",
            "reviewer_identity_id": reviewer_id,
            "due_in_days": 7,
            "on_due": "none",
            "recurrence": "none",
            "start_enabled": False,
            "is_active": True,
        },
    )
    check.ok("create template", status == 201, f"id={template.get('id') if template else None}")
    template_id = template["id"]

    def _run_now(base):
        req = urllib.request.Request(
            base + f"/api/campaign-templates/{template_id}/run",
            data=b"{}",
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        jar = http.cookiejar.CookieJar()
        op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
        login_req = urllib.request.Request(
            base + "/api/auth/login",
            data=json.dumps({"username": USERNAME, "password": PASSWORD}).encode(),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        op.open(login_req).read()
        with op.open(req, timeout=120) as resp:
            return resp.status

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = list(
            pool.map(_run_now, [f"http://{instances[0]}:8095", f"http://{instances[1]}:8095"])
        )
    check.ok(
        "two simultaneous Run now both answered",
        all(c == 200 for c in codes),
        f"codes={codes}",
    )

    async def _template_run_count() -> int:
        async with SessionLocal() as session:
            return int(
                await session.scalar(
                    text("SELECT COUNT(*) FROM campaign_template_runs WHERE template_id = :tid"),
                    {"tid": template_id},
                )
                or 0
            )

    runs = asyncio.run(_run_db(_template_run_count))
    check.ok("exactly one template run (idempotent per minute)", runs == 1, f"runs={runs}")

    # 5. audit chain verifies
    status, verify = request_a("GET", "/api/audit/verify")
    check.ok(
        "audit chain verifies",
        status == 200 and verify.get("ok") is True,
        f"checked={verify.get('checked')}",
    )

    # 6. the worker holds a lease for every scheduler job
    async def _lease_holders() -> dict[str, str | None]:
        async with SessionLocal() as session:
            rows = (await session.execute(text("SELECT name, holder FROM scheduler_leases"))).all()
            return {name: holder for name, holder in rows}

    holders = asyncio.run(_run_db(_lease_holders))
    leased = {job for job in EXPECTED_JOBS if holders.get(job)}
    check.ok(
        "worker holds a lease for every scheduler job",
        leased == EXPECTED_JOBS,
        f"leased={sorted(leased)} missing={sorted(EXPECTED_JOBS - leased)}",
    )

    print(f"\n{check.passed} checks passed")


if __name__ == "__main__":
    main()
