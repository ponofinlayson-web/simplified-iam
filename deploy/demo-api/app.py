"""A tiny demo REST API for the Simplified-IAM Web API connector.

It exists so the generic connector can be exercised end to end (preview, sync, paging,
auth) without a real SaaS subscription. It is deliberately fake:

- ``POST /oauth/token`` — client-credentials grant that accepts *any* credentials.
- ``GET  /v1/users`` — 45 users, authenticated with bearer **or** API key, paged two ways:
  - ``?per_page=&page=`` — limit-offset paging (default; ``page`` is 1-based)
  - ``?paging=cursor&cursor=&limit=`` — cursor paging over the same data
- ``GET  /v1/roles`` — the entitlement catalog.

Every user carries a pipe-delimited ``roles`` field, which is what the connector turns
into entitlements. It must never be reachable from the public internet.
"""

from __future__ import annotations

from typing import Any

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

BEARER_TOKEN = "demo-bearer-token"
API_KEY = "demo-api-key"
CLIENT_ID = "demo-client"
CLIENT_SECRET = "demo-secret"
TOTAL_USERS = 45
DEFAULT_PAGE_SIZE = 20

ROLES: list[dict[str, Any]] = [
    {"id": "role-admin", "name": "admins", "description": "Administrators", "type": "role"},
    {"id": "role-dev", "name": "developers", "description": "Developers", "type": "role"},
    {"id": "role-ops", "name": "ops", "description": "Operations", "type": "role"},
    {"id": "role-audit", "name": "auditors", "description": "Auditors", "type": "role"},
]

FIRST = ["Ada", "Grace", "Alan", "Edsger", "Barbara", "Donald", "Margaret", "Linus", "Katherine"]
LAST = ["Lovelace", "Hopper", "Turing", "Dijkstra", "Liskov", "Knuth", "Hamilton", "Torvalds"]


def _user(index: int) -> dict[str, Any]:
    first = FIRST[index % len(FIRST)]
    last = LAST[index % len(LAST)]
    roles = ["developers"]
    if index % 3 == 0:
        roles.append("admins")
    if index % 5 == 0:
        roles.append("ops")
    if index % 7 == 0:
        roles.append("auditors")
    return {
        "id": f"usr-{index:03d}",
        "login": f"{first.lower()}.{last.lower()}{index}@example.com",
        "email": f"{first.lower()}.{last.lower()}{index}@example.com",
        "name": f"{first} {last}",
        "enabled": index % 11 != 10,
        "roles": "|".join(roles),
        "department": {"name": "Engineering" if index % 2 == 0 else "Operations"},
        "title": "Engineer" if index % 2 == 0 else "Analyst",
    }


USERS: list[dict[str, Any]] = [_user(index) for index in range(TOTAL_USERS)]

app = FastAPI(title="demo-api", version="0.4.0")


def _authorized(request: Request) -> bool:
    """Accept a bearer token, or an API key in ``X-API-Key`` (both demo credentials)."""
    if request.headers.get("authorization") == f"Bearer {BEARER_TOKEN}":
        return True
    return request.headers.get("x-api-key") == API_KEY


@app.get("/healthz")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/oauth/token")
async def token(request: Request) -> Any:
    form = await request.form()
    if form.get("grant_type") != "client_credentials":
        return JSONResponse(status_code=400, content={"error": "unsupported_grant_type"})
    if form.get("client_id") != CLIENT_ID or form.get("client_secret") != CLIENT_SECRET:
        return JSONResponse(status_code=401, content={"error": "invalid_client"})
    return {
        "access_token": BEARER_TOKEN,
        "token_type": "Bearer",
        "expires_in": 3600,
    }


@app.get("/v1/users")
async def users(request: Request) -> Any:
    if not _authorized(request):
        return JSONResponse(status_code=401, content={"message": "authentication failed"})

    if request.query_params.get("paging") == "cursor":
        limit = int(request.query_params.get("limit", DEFAULT_PAGE_SIZE) or DEFAULT_PAGE_SIZE)
        cursor = request.query_params.get("cursor")
        start = int(cursor) if cursor else 0
        window = USERS[start : start + limit]
        return {
            "data": {"items": window},
            "meta": {"next_cursor": str(start + limit) if start + limit < len(USERS) else None},
        }

    per_page = int(request.query_params.get("per_page", DEFAULT_PAGE_SIZE) or DEFAULT_PAGE_SIZE)
    page_number = max(1, int(request.query_params.get("page", 1) or 1))
    start = (page_number - 1) * per_page
    window = USERS[start : start + per_page]
    return {
        "data": {"items": window, "total": len(USERS)},
        "meta": {"page": page_number, "per_page": per_page},
    }


@app.get("/v1/roles")
async def roles(request: Request) -> Any:
    if not _authorized(request):
        return JSONResponse(status_code=401, content={"message": "authentication failed"})
    return {"data": ROLES, "meta": {"count": len(ROLES)}}


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8080)
