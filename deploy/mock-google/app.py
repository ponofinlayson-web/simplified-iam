"""A small Google Workspace Directory API stand-in for the Simplified-IAM connector (demo only).

It speaks just enough of the Admin SDK Directory API to exercise the Google Workspace connector
end to end without a real tenant:

- ``POST /token`` — the OAuth2 token endpoint. Every assertion is **verified** (RS256 signature
  against the key this mock generated, plus ``aud`` / ``sub`` / ``scope`` / ``exp``), so a
  screenshot or smoke that shows "connected" proves a real signed JWT, not a stub.
- ``GET /admin/service-account`` — the service-account key file the operator would paste into
  the wizard (the private key never leaves this container otherwise).
- ``GET /admin/directory/v1/users`` (``nextPageToken`` paging), ``/groups``,
  ``/groups/{id}/members``, ``/roles`` and ``/roleAssignments`` with the recorded shapes.

Deliberately fake, and must never be reachable from the public internet: 24 users in 4 groups,
2 suspended, 1 super admin, 1 delegated admin, 3 admin roles (the built-in super-admin role
plus two custom ones), one archived user.
"""

from __future__ import annotations

import os
import secrets
import time
from typing import Any

import jwt
import uvicorn
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

CLIENT_EMAIL = "sia-demo-sa@sia-demo-project.iam.gserviceaccount.com"
# The token URL is also the assertion's ``aud``: it must be the address the *app* reaches,
# which is why it is configurable (compose hostname by default).
TOKEN_URL = os.environ.get("MOCK_GOOGLE_TOKEN_URL", "http://mock-google:8080/token")
SUBJECT = os.environ.get("MOCK_GOOGLE_SUBJECT", "admin@corp.example.com")
DOMAIN = "corp.example.com"
SCOPES = (
    "https://www.googleapis.com/auth/admin.directory.user.readonly",
    "https://www.googleapis.com/auth/admin.directory.group.readonly",
    "https://www.googleapis.com/auth/admin.directory.rolemanagement.readonly",
)
PAGE = 10  # the mock's own page size (nextPageToken), independent of maxResults

FIRST = ["Ada", "Grace", "Alan", "Edsger", "Barbara", "Donald", "Margaret", "Linus"]
LAST = ["Lovelace", "Hopper", "Turing", "Dijkstra", "Liskov", "Knuth", "Hamilton", "Torvalds"]
ORG_UNITS = ["/Corp/Engineering", "/Corp/Sales", "/Corp/People", "/Corp/Finance"]
GROUPS = [
    ("eng@corp.example.com", "Engineering", "Product engineering"),
    ("sales@corp.example.com", "Sales", "Sales team"),
    ("people@corp.example.com", "People Ops", "HR operations"),
    ("all@corp.example.com", "All staff", "Everyone"),
]
ROLES = [
    {"roleId": "superadmin", "roleName": "_SUPER_ADMIN_ROLE_NAME", "isSuperAdminRole": True},
    {
        "roleId": "helpdesk",
        "roleName": "Help Desk",
        "roleDescription": "Reset passwords and unlock accounts",
        "isSuperAdminRole": False,
    },
    {
        "roleId": "compliance",
        "roleName": "Compliance Auditor",
        "roleDescription": "Read-only audit access",
        "isSuperAdminRole": False,
    },
]
SUSPENDED = {7, 18}
ARCHIVED = {20}
SUPER_ADMINS = {1}
DELEGATED_ADMINS = {5}
ROLE_ASSIGNMENTS = [
    ("superadmin", 1),
    ("helpdesk", 5),
    ("helpdesk", 12),
    ("compliance", 9),
]

_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PRIVATE_KEY_PEM = (
    _key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    .decode()
    .strip()
)
_PUBLIC_KEY = _key.public_key()

app = FastAPI(title="mock-google", docs_url=None, redoc_url=None)


def _user(number: int) -> dict[str, Any]:
    first = FIRST[(number - 1) % len(FIRST)]
    last = LAST[(number - 1) % len(LAST)]
    email = f"{first.lower()}.{last.lower()}{number}@{DOMAIN}"
    return {
        "id": f"uid-{number:03d}",
        "primaryEmail": email,
        "name": {"fullName": f"{first} {last}", "givenName": first, "familyName": last},
        "aliases": [f"{first.lower()}{number}@{DOMAIN}"],
        "suspended": number in SUSPENDED,
        "archived": number in ARCHIVED,
        "orgUnitPath": ORG_UNITS[(number - 1) % len(ORG_UNITS)],
        "isAdmin": number in SUPER_ADMINS,
        "isDelegatedAdmin": number in DELEGATED_ADMINS,
        "lastLoginTime": f"2026-{(number % 12) + 1:02d}-{(number % 27) + 1:02d}T09:30:00.000Z",
        "creationTime": f"20{15 + number % 10}-0{number % 9 + 1}-10T08:00:00.000Z",
        "lastModifiedTime": "2026-11-30T08:00:00.000Z",
        "department": "Engineering" if number % 2 else "Sales",
        "title": "Staff Engineer" if number % 3 == 0 else "Engineer",
        "locations": [{"area": "London" if number % 2 else "New York", "type": "desk"}],
        "relations": [{"type": "manager", "value": f"ada.lovelace1@{DOMAIN}"}] if number != 1 else [],
        "customSchemas": {"HR": {"employeeType": "Staff", "costCenter": [f"CC{number % 4}"]}},
    }


def _group_members() -> dict[str, list[dict[str, Any]]]:
    members: dict[str, list[dict[str, Any]]] = {group[0]: [] for group in GROUPS}
    for number in range(1, 25):
        email = _user(number)["primaryEmail"]
        members["all@corp.example.com"].append({"email": email, "type": "USER"})
        members[GROUPS[(number - 1) % 3][0]].append({"email": email, "type": "USER"})
    return members


def _reset() -> None:
    global USERS, MEMBER_LIST
    USERS = [_user(number) for number in range(1, 25)]
    MEMBER_LIST = _group_members()


USERS: list[dict[str, Any]] = []
MEMBER_LIST: dict[str, list[dict[str, Any]]] = {}
_reset()


# Issued access tokens (the mock only ever accepts tokens it handed out itself).
_TOKENS: dict[str, float] = {}


def _bearer(request: Request) -> None:
    header = request.headers.get("Authorization", "")
    token = header[7:] if header.startswith("Bearer ") else ""
    expires = _TOKENS.get(token)
    if expires is None:
        raise HTTPException(status_code=401, detail="Request had insufficient authentication scopes.")
    if expires < time.time():
        del _TOKENS[token]
        raise HTTPException(status_code=401, detail="Invalid Credentials")


def _issue_token() -> str:
    """A fresh access token valid for an hour (``ya29.`` like Google's, unguessable)."""
    token = f"ya29.a0{secrets.token_hex(24)}"
    for issued, expires in list(_TOKENS.items()):
        if expires < time.time():
            del _TOKENS[issued]
    _TOKENS[token] = time.time() + 3600
    return token


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/admin/service-account")
async def service_account() -> dict[str, Any]:
    """The key file an operator would download from Google Cloud Console (demo only)."""
    return {
        "type": "service_account",
        "project_id": "sia-demo-project",
        "client_email": CLIENT_EMAIL,
        "private_key": PRIVATE_KEY_PEM,
        "token_uri": TOKEN_URL,
    }


@app.post("/token")
async def token(request: Request) -> JSONResponse:
    """Verify a ``urn:ietf:params:oauth:grant-type:jwt-bearer`` assertion like Google would."""
    form = await request.form()
    if form.get("grant_type") != "urn:ietf:params:oauth:grant-type:jwt-bearer":
        raise HTTPException(status_code=400, detail="invalid_grant")
    assertion = str(form.get("assertion") or "")
    try:
        claims = jwt.decode(
            assertion,
            _PUBLIC_KEY,
            algorithms=["RS256"],
            audience=TOKEN_URL,
            options={"require": ["exp", "iat", "iss", "sub", "aud", "scope"]},
        )
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=400, detail=f"invalid_grant: {exc.__class__.__name__}")
    if claims["iss"] != CLIENT_EMAIL:
        raise HTTPException(status_code=400, detail="invalid_grant: unknown service account")
    if claims["sub"] != SUBJECT:
        raise HTTPException(status_code=400, detail="invalid_grant: delegation not granted")
    if set(claims["scope"].split()) - set(SCOPES):
        raise HTTPException(status_code=400, detail="invalid_scope")
    return JSONResponse(
        {"access_token": _issue_token(), "expires_in": 3600, "token_type": "Bearer"}
    )


@app.get("/admin/directory/v1/users")
async def list_users(request: Request) -> dict[str, Any]:
    _bearer(request)
    params = request.query_params
    rows = USERS
    if params.get("domain"):
        rows = [user for user in rows if user["primaryEmail"].endswith("@" + params["domain"])]
    if params.get("query"):
        needle = params["query"].lower()
        rows = [user for user in rows if needle in user["name"]["fullName"].lower()]
    page_token = params.get("pageToken")
    start = int(page_token) if page_token and page_token.isdigit() else 0
    window = rows[start : start + PAGE]
    body: dict[str, Any] = {"users": window, "kind": "admin#directory#users"}
    if start + PAGE < len(rows):
        body["nextPageToken"] = str(start + PAGE)
    return body


@app.get("/admin/directory/v1/groups")
async def list_groups(request: Request) -> dict[str, Any]:
    _bearer(request)
    groups = [
        {
            "id": f"g-{index}",
            "email": email,
            "name": name,
            "description": description,
            "directMembersCount": str(len(MEMBER_LIST[email])),
        }
        for index, (email, name, description) in enumerate(GROUPS, start=1)
    ]
    return {"groups": groups, "kind": "admin#directory#groups"}


@app.get("/admin/directory/v1/groups/{group_id}/members")
async def list_members(group_id: str, request: Request) -> dict[str, Any]:
    _bearer(request)
    index = int(group_id[2:]) if group_id.startswith("g-") and group_id[2:].isdigit() else 0
    if not 1 <= index <= len(GROUPS):
        raise HTTPException(status_code=404, detail="group not found")
    members = [
        {**member, "id": f"m-{number}", "status": "ACTIVE"}
        for number, member in enumerate(MEMBER_LIST[GROUPS[index - 1][0]], start=1)
    ]
    return {"members": members, "kind": "admin#directory#members"}


@app.get("/admin/directory/v1/roles")
async def list_roles(request: Request) -> dict[str, Any]:
    _bearer(request)
    return {"items": [dict(role) for role in ROLES], "kind": "admin#directory#roles"}


@app.get("/admin/directory/v1/roleAssignments")
async def list_assignments(request: Request) -> dict[str, Any]:
    _bearer(request)
    items = [
        {
            "roleAssignmentId": f"a-{index}",
            "roleId": role_id,
            "assignedToUserId": f"uid-{number:03d}",
            "scopeType": "CUSTOMER",
        }
        for index, (role_id, number) in enumerate(ROLE_ASSIGNMENTS, start=1)
    ]
    return {"items": items, "kind": "admin#directory#roleAssignments"}


@app.post("/admin/reset")
async def reset() -> dict[str, Any]:
    _reset()
    return {"ok": True, "users": len(USERS)}


@app.exception_handler(HTTPException)
async def _error(_: Request, exc: HTTPException) -> JSONResponse:
    status = exc.status_code
    return JSONResponse(
        {"error": {"code": status, "message": str(exc.detail), "errors": [{"reason": "demo"}]}},
        status,
    )


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8080)
