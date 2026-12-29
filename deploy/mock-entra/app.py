"""A tiny, deliberately fake Microsoft Entra ID tenant for demos and smoke tests.

Serves just enough of Microsoft Graph and the v2.0 OAuth/OIDC endpoints to exercise the
Simplified-IAM connector and the single sign-on flow end to end:

- ``POST /{tenant}/oauth2/v2.0/token`` — client-credentials and authorization-code grants
- ``GET  /{tenant}/v2.0/.well-known/openid-configuration`` and ``/discovery/v2.0/keys``
- ``GET  /v1.0/users`` and ``/v1.0/groups`` with ``@odata.nextLink`` paging, plus
  ``/groups/{id}/members``, ``/users/{id}/memberOf``, ``/users/{id}/appRoleAssignments`` and
  ``/users/{id}/transitiveMemberOf/microsoft.graph.directoryRole``
- ``GET  /v1.0/users/delta`` and ``/v1.0/groups/delta`` with a stored ``$deltatoken`` link
  that returns only changed objects (and ``@removed`` tombstones), plus a resyncRequired path
- ``GET  /{tenant}/oauth2/v2.0/authorize`` — a stub consent page that immediately redirects
  back with a code for the demo user ``alice@contoso.example``

Nothing here is a real Microsoft implementation: the JWKS is generated at startup and the
authorize page never asks for a password. It must never be reachable from the public internet.
"""

from __future__ import annotations

import base64
import copy
import time
import urllib.parse
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import uvicorn
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse

TENANT = "contoso.onmicrosoft.com"
CLIENT_ID = "00000000-0000-0000-0000-0000000000001111"
CLIENT_SECRET = "mock-entra-secret"
PAGE_SIZE = 2  # tiny on purpose, so paging is visible in a demo
# Sign-in times are computed at start-up so the demo user is "recent" and the dormant one is
# 220 days old whatever day the mock runs on (Phase I risk signals).
MOCK_NOW = datetime.now(UTC).replace(tzinfo=None)

USERS: list[dict[str, Any]] = [
    {
        "id": "user-alice",
        "userPrincipalName": "alice@contoso.example",
        "mail": "alice@contoso.example",
        "displayName": "Alice Anderson",
        "givenName": "Alice",
        "surname": "Anderson",
        "jobTitle": "Platform engineer",
        "department": "Engineering",
        "officeLocation": "Oslo",
        "accountEnabled": True,
        "signInActivity": {"lastSignInDateTime": MOCK_NOW.isoformat()},
    },
    {
        "id": "user-bob",
        "userPrincipalName": "bob@contoso.example",
        "mail": "bob@contoso.example",
        "displayName": "Bob Brown",
        "givenName": "Bob",
        "surname": "Brown",
        "jobTitle": "Finance analyst",
        "department": "Finance",
        "officeLocation": "Bergen",
        "accountEnabled": True,
        # 200+ days before "now": the dormant-account risk signal (Phase I).
        "signInActivity": {
            "lastSignInDateTime": (MOCK_NOW - timedelta(days=220)).isoformat()
        },
    },
    {
        "id": "user-carol",
        "userPrincipalName": "carol@contoso.example",
        "mail": "carol@contoso.example",
        "displayName": "Carol Clark",
        "givenName": "Carol",
        "surname": "Clark",
        "jobTitle": "Auditor",
        "department": "Audit",
        "officeLocation": "Trondheim",
        "accountEnabled": False,
    },
]

GROUPS: list[dict[str, Any]] = [
    {
        "id": "group-eng",
        "displayName": "Engineering",
        "description": "Engineering team",
        "mailEnabled": False,
        "securityEnabled": True,
        "groupTypes": [],
        "mailNickname": "engineering",
    },
    {
        "id": "group-finance",
        "displayName": "Finance",
        "description": "Finance team",
        "mailEnabled": False,
        "securityEnabled": True,
        "groupTypes": [],
        "mailNickname": "finance",
    },
    {
        "id": "group-admins",
        "displayName": "Contoso Admins",
        "description": "Tenant administrators",
        "mailEnabled": True,
        "securityEnabled": True,
        "groupTypes": ["Unified"],
        "mailNickname": "contosoadmins",
    },
]

MEMBERS: dict[str, list[str]] = {
    "group-eng": ["user-alice"],
    "group-finance": ["user-bob"],
    "group-admins": ["user-alice", "user-bob"],
}

APP_ROLES: dict[str, list[dict[str, Any]]] = {
    "user-alice": [
        {
            "id": "appr-1",
            "appRoleId": "role-admin",
            "displayName": "Admin",
            "resourceDisplayName": "Simplified-IAM",
            "resourceId": "app-sia",
        }
    ],
    "user-bob": [
        {
            "id": "appr-2",
            "appRoleId": "role-reader",
            "displayName": "Reader",
            "resourceDisplayName": "Simplified-IAM",
            "resourceId": "app-sia",
        }
    ],
}

ISSUER = f"http://mock-entra:8080/{TENANT}/v2.0"

# Active directory-role assignments (Phase F). Keys are real Microsoft template ids so the
# shipped role catalog links them by ``catalog_key``; ``id`` is the per-tenant role object id.
DIRECTORY_ROLES: dict[str, list[dict[str, Any]]] = {
    "user-alice": [
        {
            "@odata.type": "#microsoft.graph.directoryRole",
            "id": "dirrole-user-admin",
            "displayName": "User Administrator",
            "description": "Can manage users and groups, including resetting passwords.",
            "roleTemplateId": "fe930be7-5e62-47db-91af-98c3a49a38b1",
        }
    ],
    "user-bob": [],
    "user-carol": [
        {
            "@odata.type": "#microsoft.graph.directoryRole",
            "id": "dirrole-global-reader",
            "displayName": "Global Reader",
            "description": None,
            "roleTemplateId": "f2ef992c-3afb-46b9-b7cf-a126ee74c451",
        }
    ],
}

# Phase O2 delta aggregation: a change log per collection. The delta endpoint serves the
# entries changed since the previous delta link, then clears the log; the link captures the
# baseline. Removed objects are tracked so they are returned as ``@removed`` once.
_USER_CHANGES: dict[str, str] = {}  # user_id -> "added" | "modified" | "removed"
_GROUP_CHANGES: dict[str, str] = {}
_NEXT_DELTA_TOKEN = 1
_force_resync = False
_users_delta_served = 0
_groups_delta_served = 0

# A pristine snapshot of the seeded directory, so ``/admin/reset`` can restore it between
# smoke runs (the smoke mutates USERS / GROUPS in place).
_INITIAL_USERS = copy.deepcopy(USERS)
_INITIAL_GROUPS = copy.deepcopy(GROUPS)
_INITIAL_MEMBERS = copy.deepcopy(MEMBERS)
_INITIAL_APP_ROLES = copy.deepcopy(APP_ROLES)
_INITIAL_DIRECTORY_ROLES = copy.deepcopy(DIRECTORY_ROLES)


def _reset_directory() -> None:
    global USERS, GROUPS, MEMBERS, APP_ROLES, DIRECTORY_ROLES
    global _USER_CHANGES, _GROUP_CHANGES, _NEXT_DELTA_TOKEN, _force_resync
    global _users_delta_served, _groups_delta_served
    USERS = copy.deepcopy(_INITIAL_USERS)
    GROUPS = copy.deepcopy(_INITIAL_GROUPS)
    MEMBERS = copy.deepcopy(_INITIAL_MEMBERS)
    APP_ROLES = copy.deepcopy(_INITIAL_APP_ROLES)
    DIRECTORY_ROLES = copy.deepcopy(_INITIAL_DIRECTORY_ROLES)
    _USER_CHANGES = {}
    _GROUP_CHANGES = {}
    _NEXT_DELTA_TOKEN = 1
    _force_resync = False
    _users_delta_served = 0
    _groups_delta_served = 0


def _next_delta_link(kind: str) -> str:
    global _NEXT_DELTA_TOKEN
    token = _NEXT_DELTA_TOKEN
    _NEXT_DELTA_TOKEN += 1
    return f"http://mock-entra:8080/v1.0/{kind}/delta?$deltatoken={token}"


def _changed_objects(collection: list[dict[str, Any]], changes: dict[str, str]) -> list[dict[str, Any]]:
    """Build the delta ``value`` array: removed entries become ``@removed`` objects."""
    by_id = {entry["id"]: entry for entry in collection}
    value: list[dict[str, Any]] = []
    for object_id, kind in list(changes.items()):
        if kind == "removed":
            value.append({"@removed": {"reason": "deleted"}, "id": object_id})
        elif object_id in by_id:
            value.append(by_id[object_id])
        changes.pop(object_id, None)
    return value


# Authorization codes issued by the stub consent page, keyed by code → nonce. The OIDC
# token request does not carry the nonce, so the IdP has to remember it per code.
_CODES: dict[str, str] = {}

app = FastAPI(title="mock-entra", docs_url=None, redoc_url=None)

# Generated at import time: the smoke test reads /discovery/v2.0/keys, so no key material
# needs to be baked into the image.
_PRIVATE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_KID = "mock-entra-key-1"


def _b64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode().rstrip("=")


def _jwks() -> dict[str, Any]:
    numbers = _PRIVATE_KEY.public_key().public_numbers()
    return {
        "keys": [
            {
                "kty": "RSA",
                "use": "sig",
                "alg": "RS256",
                "kid": _KID,
                "n": _b64url(numbers.n.to_bytes((numbers.n.bit_length() + 7) // 8, "big")),
                "e": _b64url(numbers.e.to_bytes((numbers.e.bit_length() + 7) // 8, "big")),
            }
        ]
    }


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok", "service": "mock-entra"}


@app.get("/{tenant}/v2.0/.well-known/openid-configuration")
async def discovery(tenant: str) -> dict[str, Any]:
    base = f"http://mock-entra:8080/{tenant}/v2.0"
    return {
        "issuer": base,
        "authorization_endpoint": f"http://mock-entra:8080/{tenant}/v2.0/oauth2/v2.0/authorize",
        "token_endpoint": f"http://mock-entra:8080/{tenant}/v2.0/oauth2/v2.0/token",
        "jwks_uri": f"{base}/discovery/v2.0/keys",
        "scopes_supported": ["openid", "profile", "email"],
        "response_types_supported": ["code"],
        "id_token_signing_alg_values_supported": ["RS256"],
    }


@app.get("/{tenant}/v2.0/discovery/v2.0/keys")
async def jwks(tenant: str) -> dict[str, Any]:
    return _jwks()


@app.post("/{tenant}/v2.0/oauth2/v2.0/token")
async def token(tenant: str, request: Request) -> JSONResponse:
    form = urllib.parse.parse_qs((await request.body()).decode())
    grant_type = form.get("grant_type", [""])[0]
    client_id = form.get("client_id", [""])[0]
    client_secret = form.get("client_secret", [""])[0]
    if client_id != CLIENT_ID or client_secret != CLIENT_SECRET:
        return JSONResponse(
            status_code=400,
            content={
                "error": "invalid_client",
                "error_description": "AADSTS7000215: Invalid client secret provided.",
            },
        )
    now = int(time.time())
    if grant_type == "client_credentials":
        return {
            "token_type": "Bearer",
            "expires_in": 3600,
            "access_token": "mock-graph-access-token",
        }
    if grant_type == "authorization_code":
        code = form.get("code", [""])[0]
        verifier = form.get("code_verifier", [""])[0]
        if not code.startswith("mock-code-"):
            return JSONResponse(
                status_code=400,
                content={"error": "invalid_grant", "error_description": "Unknown code"},
            )
        if not verifier:
            return JSONResponse(
                status_code=400,
                content={"error": "invalid_request", "error_description": "code_verifier required"},
            )
        id_token = jwt.encode(
            {
                "iss": ISSUER,
                "sub": "user-alice",
                "aud": CLIENT_ID,
                "exp": now + 3600,
                "iat": now,
                "nonce": _CODES.pop(code, ""),
                "preferred_username": "alice@contoso.example",
                "email": "alice@contoso.example",
                "name": "Alice Anderson",
                "given_name": "Alice",
                "family_name": "Anderson",
            },
            _PRIVATE_KEY,
            algorithm="RS256",
            headers={"kid": _KID},
        )
        return {
            "token_type": "Bearer",
            "scope": "openid profile email",
            "expires_in": 3600,
            "access_token": "mock-user-access-token",
            "id_token": id_token,
        }
    return JSONResponse(
        status_code=400,
        content={"error": "unsupported_grant_type"},
    )


def _bearer(request: Request) -> bool:
    header = request.headers.get("authorization", "")
    return header == "Bearer mock-graph-access-token"


def _unauthorized() -> JSONResponse:
    return JSONResponse(status_code=401, content={"error": {"code": "InvalidAuthenticationToken"}})


@app.get("/v1.0/users")
async def users(request: Request) -> dict[str, Any]:
    if not _bearer(request):
        return _unauthorized()
    skip = int(request.query_params.get("$skiptoken", "0") or 0)
    page = USERS[skip : skip + PAGE_SIZE]
    next_link = None
    if skip + PAGE_SIZE < len(USERS):
        query = dict(request.query_params)
        query["$skiptoken"] = str(skip + PAGE_SIZE)
        next_link = f"http://mock-entra:8080/v1.0/users?{urllib.parse.urlencode(query)}"
    payload: dict[str, Any] = {"value": page}
    if next_link:
        payload["@odata.nextLink"] = next_link
    return payload


@app.get("/v1.0/groups")
async def groups(request: Request) -> dict[str, Any]:
    if not _bearer(request):
        return _unauthorized()
    return {"value": GROUPS}


@app.get("/v1.0/users/delta")
async def users_delta(request: Request) -> Any:
    global _force_resync, _users_delta_served
    if not _bearer(request):
        return _unauthorized()
    if _force_resync and "$deltatoken" in request.query_params:
        _force_resync = False
        return JSONResponse(
            status_code=410,
            content={"error": {"code": "resyncRequired", "message": "delta link expired"}},
        )
    if "$deltatoken" in request.query_params:
        value = _changed_objects(USERS, _USER_CHANGES)
        _users_delta_served += len(value)
    else:
        value = list(USERS)
        _USER_CHANGES.clear()
        _users_delta_served += len(value)
    return {"value": value, "@odata.deltaLink": _next_delta_link("users")}


@app.get("/v1.0/groups/delta")
async def groups_delta(request: Request) -> Any:
    global _groups_delta_served
    if not _bearer(request):
        return _unauthorized()
    if "$deltatoken" in request.query_params:
        value = _changed_objects(GROUPS, _GROUP_CHANGES)
        _groups_delta_served += len(value)
    else:
        value = list(GROUPS)
        _GROUP_CHANGES.clear()
        _groups_delta_served += len(value)
    return {"value": value, "@odata.deltaLink": _next_delta_link("groups")}


@app.get("/v1.0/groups/{group_id}/members")
async def members(group_id: str, request: Request) -> dict[str, Any]:
    if not _bearer(request):
        return _unauthorized()
    return {
        "value": [
            {"@odata.type": "#microsoft.graph.directoryObject", "id": member}
            for member in MEMBERS.get(group_id, [])
        ]
    }


@app.get("/v1.0/users/{user_id}/memberOf")
async def user_member_of(user_id: str, request: Request) -> dict[str, Any]:
    """Reverse-map of ``MEMBERS`` for the delta path's per-user membership resolution."""
    if not _bearer(request):
        return _unauthorized()
    group_names = {group["id"]: group["displayName"] for group in GROUPS}
    return {
        "value": [
            {"id": group_id, "displayName": group_names.get(group_id, group_id)}
            for group_id, member_ids in MEMBERS.items()
            if user_id in member_ids
        ]
    }


@app.get("/v1.0/users/{user_id}/appRoleAssignments")
async def app_roles(user_id: str, request: Request) -> dict[str, Any]:
    if not _bearer(request):
        return _unauthorized()
    return {"value": APP_ROLES.get(user_id, [])}


@app.get("/v1.0/users/{user_id}/transitiveMemberOf/microsoft.graph.directoryRole")
async def directory_roles(user_id: str, request: Request) -> dict[str, Any]:
    if not _bearer(request):
        return _unauthorized()
    return {"value": DIRECTORY_ROLES.get(user_id, [])}


@app.get("/v1.0/servicePrincipals/{principal_id}")
async def service_principal(principal_id: str, request: Request) -> dict[str, Any]:
    if not _bearer(request):
        return _unauthorized()
    return {
        "id": "app-sia",
        "displayName": "Simplified-IAM",
        "appRoles": [
            {"id": "role-admin", "displayName": "Admin", "value": "admin", "description": ""},
            {"id": "role-reader", "displayName": "Reader", "value": "reader", "description": ""},
        ],
    }


@app.get("/{tenant}/v2.0/oauth2/v2.0/authorize", response_class=HTMLResponse)
async def authorize(tenant: str, request: Request) -> Any:
    """Stub consent page: auto-approves the demo user and redirects back with a code.

    A short interstitial page is returned first so the flow is visible in a browser demo;
    the smoke test follows the ``meta refresh`` target directly.
    """
    redirect_uri = request.query_params.get("redirect_uri", "")
    state = request.query_params.get("state", "")
    nonce = request.query_params.get("nonce", "")
    code = f"mock-code-{int(time.time() * 1000)}"
    _CODES[code] = nonce
    target = f"{redirect_uri}?{urllib.parse.urlencode({'code': code, 'state': state})}"
    return HTMLResponse(
        "<!doctype html><html><head>"
        f'<meta http-equiv="refresh" content="1;url={target}" />'
        "<title>mock-entra sign in</title></head>"
        "<body style='font-family:system-ui;max-width:32rem;margin:4rem auto'>"
        "<h1>mock-entra</h1>"
        "<p>Signing in as <strong>alice@contoso.example</strong>…</p>"
        f'<p><a href="{target}">Continue</a></p>'
        "</body></html>"
    )


# Phase O2: admin mutation + stats endpoints so the delta smoke can mutate the directory,
# simulate an expired link and read the "objects served" counter. Demo/mock only.


@app.post("/admin/users/{user_id}/touch")
async def admin_touch_user(user_id: str, request: Request) -> dict[str, Any]:
    body = await request.json()
    for entry in USERS:
        if entry["id"] == user_id:
            for key, value in body.items():
                entry[key] = value
            _USER_CHANGES[user_id] = "modified"
            return {"ok": True, "user_id": user_id}
    return JSONResponse(status_code=404, content={"detail": "no such user"})


@app.delete("/admin/users/{user_id}")
async def admin_remove_user(user_id: str) -> dict[str, Any]:
    for index, entry in enumerate(USERS):
        if entry["id"] == user_id:
            USERS.pop(index)
            _USER_CHANGES[user_id] = "removed"
            return {"ok": True, "user_id": user_id}
    return JSONResponse(status_code=404, content={"detail": "no such user"})


@app.post("/admin/users")
async def admin_add_user(request: Request) -> dict[str, Any]:
    body = await request.json()
    USERS.append(body)
    _USER_CHANGES[body["id"]] = "added"
    return {"ok": True, "user_id": body["id"]}


@app.post("/admin/resync-required")
async def admin_resync_required() -> dict[str, Any]:
    global _force_resync
    _force_resync = True
    return {"ok": True, "force_resync": True}


@app.post("/admin/reset")
async def admin_reset() -> dict[str, Any]:
    _reset_directory()
    return {"ok": True, "users": len(USERS), "groups": len(GROUPS)}


@app.get("/admin/stats")
async def admin_stats() -> dict[str, Any]:
    return {
        "users_delta_served": _users_delta_served,
        "groups_delta_served": _groups_delta_served,
        "user_changes": len(_USER_CHANGES),
        "force_resync": _force_resync,
        "users": len(USERS),
    }


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8080)
