"""A small SCIM 2.0 server for the Simplified-IAM SCIM connector (demo only).

It speaks just enough of RFC 7644 to exercise the connector end to end without a real
identity provider: ``GET /Users`` (``startIndex`` / ``count`` paging, ``filter`` on
``userType``), ``GET /Groups`` (with ``members``), the enterprise extension, bearer-token
auth and a page-size cap so even a default ``page_size`` of 100 walks three pages.

Deliberately fake, and must never be reachable from the public internet:
- 64 users in 8 groups; 4 inactive; 2 without a work address (one with only a home email,
  one with none at all).
- ``POST /admin/remove/{id}`` deletes a user so a smoke can prove the deletion guard, and
  ``POST /admin/reset`` restores the full directory so the smoke is re-runnable.
"""

from __future__ import annotations

import os
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

BEARER_TOKEN = os.environ.get("MOCK_SCIM_TOKEN", "mock-scim-token")
ENTERPRISE = "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User"
USER_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:User"
GROUP_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:Group"
LIST_RESPONSE = "urn:ietf:params:scim:api:messages:2.0:ListResponse"
ERROR_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:Error"
MAX_PAGE = 30  # the server's own cap: a count above this is answered with MAX_PAGE rows

FIRST = ["Ada", "Grace", "Alan", "Edsger", "Barbara", "Donald", "Margaret", "Linus"]
LAST = ["Lovelace", "Hopper", "Turing", "Dijkstra", "Liskov", "Knuth", "Hamilton", "Torvalds"]
GROUP_NAMES = [
    ("Engineering", "Product engineering"),
    ("Ops", "Site reliability and operations"),
    ("Finance", "Finance and accounting"),
    ("People", "Human resources"),
    ("Sales", "Sales"),
    ("Support", "Customer support"),
    ("Security", "Security engineering"),
    ("Contractors", "External contractors"),
]
DEPARTMENTS = [
    "Engineering",
    "Operations",
    "Finance",
    "People",
    "Sales",
    "Support",
    "Security",
    "Engineering",
]
INACTIVE_IDS = {17, 33, 48, 61}
NO_WORK_EMAIL_IDS = {12, 29}  # 12: home only; 29: no emails at all
EMPLOYEE_TYPES = {i: ("Contractor" if i % 5 == 0 else "Employee") for i in range(1, 65)}

app = FastAPI(title="mock-scim", docs_url=None, redoc_url=None)


def _user(number: int) -> dict[str, Any]:
    first = FIRST[(number - 1) % len(FIRST)]
    last = LAST[(number - 1) % len(LAST)]
    group_index = (number - 1) % 8 + 1
    user: dict[str, Any] = {
        "schemas": [USER_SCHEMA, ENTERPRISE],
        "id": f"user-{number:03d}",
        "userName": f"{first.lower()}.{last.lower()}{number}",
        "name": {"formatted": f"{first} {last}", "familyName": last, "givenName": first},
        "displayName": f"{first} {last}",
        "active": number not in INACTIVE_IDS,
        "emails": [
            {
                "value": f"{first.lower()}.{last.lower()}{number}@corp.example.com",
                "type": "work",
                "primary": True,
            }
        ],
        "userType": EMPLOYEE_TYPES[number],
        "title": "Staff Engineer" if number % 3 == 0 else "Engineer",
        "groups": [{"value": f"grp-{group_index}", "display": GROUP_NAMES[group_index - 1][0]}],
        "meta": {
            "resourceType": "User",
            "created": "2020-01-01T00:00:00Z",
            "lastModified": "2025-06-01T00:00:00Z",
        },
        ENTERPRISE: {
            "employeeNumber": f"E{number:04d}",
            "department": DEPARTMENTS[(number - 1) % len(DEPARTMENTS)],
            "division": "Platform" if number % 2 else "Corporate",
            "manager": {"value": "user-001"} if number != 1 else {},
        },
    }
    if number in NO_WORK_EMAIL_IDS:
        user["emails"] = [{"value": f"home{number}@example.com", "type": "home"}] if number == 12 else []
    return user


USERS: dict[str, dict[str, Any]] = {}
GROUPS: list[dict[str, Any]] = []


def _reset() -> None:
    """Rebuild the directory (also the smoke's ``POST /admin/reset`` hook)."""
    USERS.clear()
    USERS.update({f"user-{n:03d}": _user(n) for n in range(1, 65)})
    GROUPS.clear()
    for index, (name, description) in enumerate(GROUP_NAMES, start=1):
        GROUPS.append(
            {
                "schemas": [GROUP_SCHEMA],
                "id": f"grp-{index}",
                "displayName": name,
                "description": description,
                "members": [
                    {
                        "value": user_id,
                        "display": user["displayName"],
                        "$ref": f"https://mock-scim/Users/{user_id}",
                    }
                    for user_id, user in USERS.items()
                    if any(group["value"] == f"grp-{index}" for group in user["groups"])
                ],
                "meta": {
                    "resourceType": "Group",
                    "created": "2020-01-01T00:00:00Z",
                    "lastModified": "2025-06-01T00:00:00Z",
                },
            }
        )


_reset()


def _page(resources: list[dict[str, Any]], request: Request) -> dict[str, Any]:
    try:
        start = max(int(request.query_params.get("startIndex", "1")), 1)
        count = int(request.query_params.get("count", str(MAX_PAGE)))
    except ValueError as exc:
        raise HTTPException(400, detail="invalid startIndex or count") from exc
    count = max(min(count, MAX_PAGE), 0)
    window = resources[start - 1 : start - 1 + count]
    return {
        "schemas": [LIST_RESPONSE],
        "totalResults": len(resources),
        "startIndex": start,
        "itemsPerPage": len(window),
        "Resources": window,
    }


def _auth(request: Request) -> None:
    header = request.headers.get("Authorization", "")
    if header != f"Bearer {BEARER_TOKEN}":
        raise HTTPException(
            401, detail="invalid bearer token", headers={"WWW-Authenticate": "Bearer"}
        )


def _matches_filter(user: dict[str, Any], expr: str) -> bool:
    # Supports exactly the shape the connector forwards: ``userType eq "Employee"``.
    for operator in (" eq ", " ne "):
        if operator in expr:
            attribute, _, literal = expr.partition(operator)
            value = user.get(attribute.strip())
            target = literal.strip().strip('"')
            return (value == target) if operator == " eq " else (value != target)
    return True


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/Users")
async def list_users(request: Request) -> dict[str, Any]:
    _auth(request)
    users = list(USERS.values())
    expr = request.query_params.get("filter")
    if expr:
        users = [user for user in users if _matches_filter(user, expr)]
    return _page(users, request)


@app.get("/Users/{user_id}")
async def get_user(user_id: str, request: Request) -> dict[str, Any]:
    _auth(request)
    if user_id not in USERS:
        raise HTTPException(404, detail="user not found")
    return USERS[user_id]


@app.get("/Groups")
async def list_groups(request: Request) -> dict[str, Any]:
    _auth(request)
    return _page(GROUPS, request)


@app.get("/Groups/{group_id}")
async def get_group(group_id: str, request: Request) -> dict[str, Any]:
    _auth(request)
    for group in GROUPS:
        if group["id"] == group_id:
            return group
    raise HTTPException(404, detail="group not found")


@app.get("/ServiceProviderConfig")
async def spc() -> dict[str, Any]:
    return {
        "schemas": ["urn:ietf:params:scim:schemas:core:2.0:ServiceProviderConfig"],
        "patch": {"supported": False},
        "bulk": {"supported": False, "maxOperations": 0, "maxPayloadSize": 0},
        "filter": {"supported": True, "maxResults": MAX_PAGE},
        "changePassword": {"supported": False},
        "sort": {"supported": False},
        "etag": {"supported": False},
        "authenticationSchemes": [
            {"type": "oauthbearertoken", "name": "OAuth Bearer Token", "primary": True}
        ],
    }


@app.post("/admin/remove/{user_id}")
async def remove_user(user_id: str) -> dict[str, Any]:
    """Smoke hook: take a user out of the directory (any caller on the compose network)."""
    if user_id not in USERS:
        raise HTTPException(404, detail="user not found")
    USERS.pop(user_id)
    for group in GROUPS:
        group["members"] = [member for member in group["members"] if member["value"] != user_id]
    return {"removed": user_id, "remaining": len(USERS)}


@app.post("/admin/reset")
async def reset() -> dict[str, Any]:
    """Smoke hook: put every removed user back so a smoke can be re-run."""
    _reset()
    return {"users": len(USERS), "groups": len(GROUPS)}


@app.exception_handler(HTTPException)
async def _scim_error(_: Request, exc: HTTPException) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={"schemas": [ERROR_SCHEMA], "status": exc.status_code, "detail": str(exc.detail)},
        headers=getattr(exc, "headers", None),
    )


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8080)
