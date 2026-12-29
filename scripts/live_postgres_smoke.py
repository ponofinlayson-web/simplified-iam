#!/usr/bin/env python3
"""Live smoke test proving Postgres parity (run inside the app container).

The stack is started with the postgres profile plus ``compose.postgres-app.yml``, so the app
connects to ``db``. Run this inside the app container with the app interpreter:

    docker cp scripts/live_postgres_smoke.py <app>:/tmp/
    docker exec <app> /app/.venv/bin/python /tmp/live_postgres_smoke.py http://127.0.0.1:8095

Checks (>= 8): health, ``alembic_version`` == head, bootstrap admin login, file source upload +
sync, a campaign with a decision, two **concurrent** audit writers through the service (both
succeed, the chain verifies), email outbox insert + pump, and the ``{items,total}`` / stats key
sets matching the SQLite shapes.
"""

from __future__ import annotations

import asyncio
import http.cookiejar
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:8095"
USERNAME = os.environ.get("SIA_SMOKE_USERNAME", "admin")
PASSWORD = os.environ.get("SIA_SMOKE_PASSWORD", "admin")
HEAD = "0012_campaign_templates_reports_scheduler"
RUN = datetime.now(UTC).strftime("%H%M%S")

SAMPLE = Path(__file__).resolve().parent.parent / "sample-data" / "employees.csv"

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


def request(method: str, path: str, body=None, raw_text: bool = False):
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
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


def _raw(method: str, path: str, body: bytes, *, content_type: str):
    req = urllib.request.Request(
        BASE + path,
        data=body,
        method=method,
        headers={"Accept": "application/json", "Content-Type": content_type},
    )
    try:
        with opener.open(req, timeout=120) as resp:
            text = resp.read().decode()
            return resp.status, (json.loads(text) if text else None)
    except urllib.error.HTTPError as exc:
        text = exc.read().decode()
        try:
            return exc.code, (json.loads(text) if text else None)
        except json.JSONDecodeError:
            return exc.code, text


def wait_for(predicate, timeout: float, *, label: str):
    import time

    deadline = time.monotonic() + timeout
    while True:
        value = predicate()
        if value:
            return value
        if time.monotonic() >= deadline:
            raise SystemExit(f"  TIMEOUT waiting for {label}")
        time.sleep(1.0)


def main() -> None:
    # 1. health
    status, health = request("GET", "/api/health")
    check.ok("GET /api/health", status == 200, f"HTTP {status}")

    # 2. database is Postgres and migrations are at head
    from app.core.settings import get_settings

    check.ok(
        "database is Postgres",
        get_settings().database_url.startswith("postgresql"),
        get_settings().database_url,
    )

    from app.db import SessionLocal

    async def _alembic_version() -> str | None:
        from sqlalchemy import text

        async with SessionLocal() as session:
            return await session.scalar(text("SELECT version_num FROM alembic_version"))

    version = asyncio.run(_alembic_version())
    check.ok("alembic_version == head", version == HEAD, f"version={version}")

    # 3. bootstrap admin login
    status, user = request("POST", "/api/auth/login", {"username": USERNAME, "password": PASSWORD})
    check.ok(
        "bootstrap admin login",
        status == 200,
        f"user={user.get('username') if user else None}",
    )

    # 4. file source upload + sync
    source = {
        "name": f"Postgres smoke {RUN}",
        "description": "Created by scripts/live_postgres_smoke.py",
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
                "title": "title",
                "location": "location",
                "entitlements": ["groups"],
            },
        },
        "correlation_config": [
            {"account_attr": "email", "identity_attr": "email", "ignore_case": True}
        ],
        "sync_interval_minutes": None,
        "delete_guard_percent": 10,
    }
    status, created = request("POST", "/api/sources", source)
    check.ok("create source", status == 201, f"id={created.get('id') if created else None}")
    source_id = created["id"]

    boundary = "----pgjsmoke"
    body = (
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="employees.csv"\r\n'
            "Content-Type: text/csv\r\n\r\n"
        ).encode()
        + SAMPLE.read_bytes()
        + f"\r\n--{boundary}--\r\n".encode()
    )
    status, upload = _raw(
        "POST",
        f"/api/sources/{source_id}/upload",
        body,
        content_type=f"multipart/form-data; boundary={boundary}",
    )
    check.ok("upload file", status == 202 and upload.get("status") == "success", f"HTTP {status}")

    status, sync = request("POST", f"/api/sources/{source_id}/sync")
    check.ok("trigger sync", status == 202, f"HTTP {status}")

    def _sync_done():
        s, run = request("GET", f"/api/syncs/{sync.get('id')}")
        return run if s == 200 and run.get("status") in {"completed", "failed"} else None

    finished = wait_for(_sync_done, 90.0, label="sync run to finish")
    check.ok(
        "sync completed",
        finished.get("status") == "completed",
        f"status={finished.get('status')}",
    )

    # 5. campaign with a decision
    status, identities = request("GET", "/api/identities?limit=200")
    check.ok(
        "sync produced identities",
        status == 200 and identities.get("total", 0) > 0,
        f"total={identities.get('total')}",
    )
    reviewer_identity = identities["items"][0]
    status, campaign = request(
        "POST",
        "/api/campaigns",
        {
            "name": f"Postgres certification {RUN}",
            "description": "Created by scripts/live_postgres_smoke.py",
            "reviewer_identity_id": reviewer_identity["id"],
            "due_at": (datetime.now(UTC) + timedelta(days=14)).isoformat(),
            "scope": {"all_sources": True},
        },
    )
    check.ok("create campaign", status == 201, f"id={campaign.get('id') if campaign else None}")
    campaign_id = campaign["id"]
    status, generated = request("POST", f"/api/campaigns/{campaign_id}/generate")
    check.ok("generate campaign items", status == 200, f"generated={generated.get('generated')}")
    status, started = request("POST", f"/api/campaigns/{campaign_id}/start")
    check.ok("start campaign", status == 200, f"status={started.get('status')}")
    status, items = request("GET", f"/api/campaigns/{campaign_id}/items?limit=500")
    check.ok(
        "campaign items listed",
        status == 200 and items.get("total", 0) > 0,
        f"total={items.get('total')}",
    )
    # The bootstrap admin has no linked identity, so its own access is never in scope; decide the
    # first item (admin may decide any item).
    item_id = items["items"][0]["id"]
    status, decided = request(
        "POST", f"/api/campaigns/{campaign_id}/items/{item_id}/decide", {"decision": "approved"}
    )
    check.ok("decide a campaign item", status == 200, f"HTTP {status}")

    # 6. two concurrent audit writers through the service, then verify the chain
    from app.core.audit import append_audit, verify_chain

    async def _concurrent_writers() -> list[int]:
        async def writer(tag: int) -> int:
            async with SessionLocal() as session:
                entry = await append_audit(
                    session,
                    actor=f"pg-writer-{tag}",
                    action="postgres.concurrent",
                    entity_type="postgres_smoke",
                    entity_id=tag,
                )
                await session.commit()
                return entry.id

        return list(await asyncio.gather(writer(1), writer(2)))

    writer_ids = asyncio.run(_concurrent_writers())
    check.ok(
        "two concurrent audit writers both succeeded",
        len(writer_ids) == 2,
        f"ids={writer_ids}",
    )

    async def _verify() -> dict:
        async with SessionLocal() as session:
            return await verify_chain(session)

    result = asyncio.run(_verify())
    check.ok(
        "audit chain verifies after concurrent writes",
        result.get("ok") is True,
        f"checked={result.get('checked')}",
    )

    # 7. email outbox insert + pump
    from app.models.email import EmailMessage

    async def _insert_outbox() -> int:
        async with SessionLocal() as session:
            row = EmailMessage(
                to=["postgres-smoke@example.com"],
                cc=[],
                subject="Postgres outbox smoke",
                body_text="body",
                body_html=None,
                template_key="postgres_smoke",
                context={},
                reference_type="postgres_smoke",
                reference_id=str(RUN),
                status="pending",
                attempts=0,
            )
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return row.id

    outbox_id = asyncio.run(_insert_outbox())
    check.ok("email outbox insert", outbox_id > 0, f"id={outbox_id}")
    status, pump = request("POST", "/api/email/pump")
    check.ok("email pump endpoint", status == 200, f"HTTP {status}")

    # 8. JSON shapes identical to SQLite
    status, identities = request("GET", "/api/identities?limit=5")
    check.ok(
        "/api/identities is {items,total}",
        status == 200 and set(identities.keys()) == {"items", "total"},
        f"keys={sorted(identities.keys())}",
    )
    identity_keys = {
        "id",
        "username",
        "email",
        "display_name",
        "lifecycle_state",
        "account_count",
        "risk_score",
        "risk_level",
    }
    first = identities["items"][0] if identities["items"] else {}
    check.ok(
        "/api/identities item key set matches SQLite",
        identity_keys <= set(first.keys()),
        f"keys={sorted(first.keys())}",
    )
    status, stats = request("GET", "/api/entitlements/stats")
    check.ok(
        "/api/entitlements/stats key set matches SQLite",
        status == 200 and set(stats.keys()) == {"total", "privileged", "by_type"},
        f"keys={sorted(stats.keys())}",
    )

    print(f"\n{check.passed} checks passed")


if __name__ == "__main__":
    main()
