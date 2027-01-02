"""Mock integrations server for the Phase Q smoke (deploy/mock-integrations).

One little FastAPI app that plays every outbound system the integrations phase talks
to, plus the receiving side of webhooks:

- ServiceNow Table API: ``GET/POST /api/now/table/{table}``,
  ``GET/PATCH /api/now/table/{table}/{sys_id}`` (basic auth; a record store keyed by
  ``sys_id``; ``correlation_id`` is recorded so the smoke can prove which SIA task
  opened the incident; ``GET /api/now/table/{table}/{sys_id}`` answers the configured
  ``servicenow_state`` string for status pulls).
- Jira REST v2: ``GET /rest/api/2/myself``, ``POST /rest/api/2/issue``,
  ``GET /rest/api/2/issue/{key}``, ``GET/POST /rest/api/2/issue/{key}/transitions``
  (Done transition preferred, exactly what the connector looks for).
- Okta system log: ``GET /api/v1/logs`` (SSWS token; one fixed event per pull whose
  ``eventId`` never changes, so a second pull proves dedupe; actor email matches the
  sample CSV so identity correlation fires).
- Webhook receiver: ``POST /hook`` records the raw body + the ``X-SIA-*`` headers;
  ``GET /hook/last`` inspects them; ``POST /admin/failmode`` flips it to 500 so the
  smoke can exercise retries.

Deliberately fake, and must never be reachable from the public internet: the compose
service uses ``expose`` only (compose-network DNS, no published ports).
"""

from __future__ import annotations

import base64
from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

app = FastAPI(title="mock-integrations", docs_url=None, redoc_url=None)

STATE: dict[str, Any] = {
    "hooks": [],  # [{"at": iso, "headers": {...}, "body": str}]
    "failmode": False,
    "incidents": {},  # sys_id -> record dict
    "incident_seq": 0,
    "issues": {},  # key -> record dict
    "issue_seq": 0,
    "servicenow_state": "In Progress",
}


def _reset() -> None:
    STATE["hooks"] = []
    STATE["failmode"] = False
    STATE["incidents"] = {}
    STATE["incident_seq"] = 0
    STATE["issues"] = {}
    STATE["issue_seq"] = 0
    STATE["servicenow_state"] = "In Progress"


def _basic_ok(request: Request) -> bool:
    header = request.headers.get("authorization") or ""
    if not header.startswith("Basic "):
        return False
    try:
        base64.b64decode(header.removeprefix("Basic ").strip(), validate=True)
    except Exception:  # noqa: BLE001 - malformed auth is just a 401
        return False
    return True


def _unauthorized() -> JSONResponse:
    return JSONResponse({"detail": "basic auth required"}, status_code=401)


# ---------------------------------------------------------------- webhook receiver


@app.post("/hook")
async def receive_hook(request: Request) -> JSONResponse:
    if STATE["failmode"]:
        return JSONResponse({"detail": "failmode"}, status_code=500)
    body = (await request.body()).decode("utf-8", errors="replace")
    STATE["hooks"].append(
        {"at": datetime.now(UTC).isoformat(), "headers": dict(request.headers), "body": body}
    )
    return JSONResponse({"ok": True})


@app.get("/hook/last")
async def hook_last() -> JSONResponse:
    hooks = STATE["hooks"]
    return JSONResponse({"count": len(hooks), "last": hooks[-1] if hooks else None})


# ---------------------------------------------------------------- admin helpers


@app.post("/admin/reset")
async def admin_reset() -> JSONResponse:
    _reset()
    return JSONResponse({"ok": True})


@app.post("/admin/failmode")
async def admin_failmode(request: Request) -> JSONResponse:
    payload = await request.json()
    STATE["failmode"] = bool(payload.get("fail"))
    return JSONResponse({"failmode": STATE["failmode"]})


@app.get("/admin/summary")
async def admin_summary() -> JSONResponse:
    return JSONResponse(
        {
            "hooks": len(STATE["hooks"]),
            "failmode": STATE["failmode"],
            "incidents": STATE["incidents"],
            "issues": STATE["issues"],
        }
    )


# ---------------------------------------------------------------- ServiceNow Table API


@app.get("/api/now/table/{table}")
async def servicenow_list(table: str, request: Request) -> JSONResponse:
    if not _basic_ok(request):
        return _unauthorized()
    return JSONResponse({"result": list(STATE["incidents"].values())[:1]})


@app.post("/api/now/table/{table}")
async def servicenow_create(table: str, request: Request) -> JSONResponse:
    if not _basic_ok(request):
        return _unauthorized()
    payload = await request.json()
    STATE["incident_seq"] += 1
    sys_id = f"sys{STATE['incident_seq']:06d}"
    record = {
        "sys_id": sys_id,
        "number": f"INC{STATE['incident_seq']:07d}",
        "short_description": payload.get("short_description"),
        "description": payload.get("description"),
        "correlation_id": payload.get("correlation_id"),
        "state": "2",
    }
    STATE["incidents"][sys_id] = record
    return JSONResponse({"result": record}, status_code=201)


@app.get("/api/now/table/{table}/{sys_id}")
async def servicenow_get(table: str, sys_id: str, request: Request) -> JSONResponse:
    if not _basic_ok(request):
        return _unauthorized()
    record = STATE["incidents"].get(sys_id)
    if record is None:
        return JSONResponse({"detail": "not found"}, status_code=404)
    return JSONResponse({"result": {"sys_id": sys_id, "state": STATE["servicenow_state"]}})


@app.patch("/api/now/table/{table}/{sys_id}")
async def servicenow_patch(table: str, sys_id: str, request: Request) -> JSONResponse:
    if not _basic_ok(request):
        return _unauthorized()
    record = STATE["incidents"].get(sys_id)
    if record is None:
        return JSONResponse({"detail": "not found"}, status_code=404)
    payload = await request.json()
    record["state"] = str(payload.get("state") or record["state"])
    return JSONResponse({"result": record})


# ---------------------------------------------------------------- Jira REST v2


@app.get("/rest/api/2/myself")
async def jira_myself(request: Request) -> JSONResponse:
    if not _basic_ok(request):
        return _unauthorized()
    return JSONResponse({"displayName": "Mock Jira", "active": True})


@app.post("/rest/api/2/issue")
async def jira_create(request: Request) -> JSONResponse:
    if not _basic_ok(request):
        return _unauthorized()
    payload = await request.json()
    STATE["issue_seq"] += 1
    key = f"SMOKE-{STATE['issue_seq']}"
    fields = payload.get("fields") or {}
    STATE["issues"][key] = {
        "key": key,
        "project": (fields.get("project") or {}).get("key"),
        "issuetype": (fields.get("issuetype") or {}).get("name"),
        "summary": fields.get("summary"),
        "status": "Open",
    }
    return JSONResponse(
        {"key": key, "self": f"http://mock-integrations:8080/rest/api/2/issue/{key}"},
        status_code=201,
    )


@app.get("/rest/api/2/issue/{key}")
async def jira_get(key: str, request: Request) -> Response:
    if not _basic_ok(request):
        return _unauthorized()
    issue = STATE["issues"].get(key)
    if issue is None:
        return JSONResponse({"errors": {}}, status_code=404)
    return JSONResponse({"key": key, "fields": {"status": {"name": issue["status"]}}})


@app.get("/rest/api/2/issue/{key}/transitions")
async def jira_transitions(key: str, request: Request) -> JSONResponse:
    if not _basic_ok(request):
        return _unauthorized()
    return JSONResponse(
        {
            "transitions": [
                {"id": "11", "name": "Start"},
                {"id": "31", "name": "Done"},
            ]
        }
    )


@app.post("/rest/api/2/issue/{key}/transitions")
async def jira_transition(key: str, request: Request) -> Response:
    if not _basic_ok(request):
        return _unauthorized()
    issue = STATE["issues"].get(key)
    if issue is None:
        return JSONResponse({"errors": {}}, status_code=404)
    payload = await request.json()
    transition_id = str((payload.get("transition") or {}).get("id") or "")
    issue["status"] = "Done" if transition_id == "31" else "Started"
    return Response(status_code=204)


# ---------------------------------------------------------------- Okta system log


@app.get("/api/v1/logs")
async def okta_logs(request: Request) -> Response:
    header = request.headers.get("authorization") or ""
    if header != "SSWS mock-ssws":
        return JSONResponse({"errorCode": "E0000011", "errorSummary": "invalid token"}, status_code=401)
    published = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    return JSONResponse(
        [
            {
                "eventId": "okta-smoke-1",
                "published": published,
                "eventType": "user.session.start",
                "severity": "INFO",
                "displayMessage": "User signed in to Simplified-IAM smoke",
                "actor": {"login": "alice@example.com", "displayName": "Alice Anderson"},
                "client": {"ipAddress": "8.8.8.8", "device": "Unknown"},
                "outcome": {"result": "SUCCESS"},
                "transaction": {"id": "tr-smoke-1"},
                "target": [{"displayName": "alice@example.com", "type": "User"}],
            }
        ]
    )
