"""Authentication tests: login, lockout, cookies, password change, RBAC."""

from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.security import (
    clear_failed_logins,
    create_session_token,
    decode_session_token,
    hash_password,
    is_locked_out,
    record_failed_login,
    verify_password,
)
from app.main import app
from app.models.user import User

pytestmark = pytest.mark.asyncio


async def test_login_sets_httponly_cookie(admin_client: AsyncClient):
    response = await admin_client.get("/api/auth/me")
    assert response.status_code == 200
    body = response.json()
    assert body["username"] == "admin"
    assert body["role"] == "admin"
    assert "password_hash" not in body and "password" not in body
    assert "sia_session" in admin_client.cookies


async def test_login_response_has_cookie_attributes(client: AsyncClient):
    response = await client.post(
        "/api/auth/login", json={"username": "admin", "password": "admin-password"}
    )
    assert response.status_code == 200
    set_cookie = response.headers.get("set-cookie", "")
    assert "sia_session=" in set_cookie
    assert "HttpOnly" in set_cookie
    assert "SameSite=lax" in set_cookie or "SameSite=Lax" in set_cookie


async def test_login_wrong_password_is_generic(client: AsyncClient):
    response = await client.post(
        "/api/auth/login", json={"username": "admin", "password": "not-the-password"}
    )
    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid username or password"}


async def test_lockout_after_max_attempts(client: AsyncClient):
    for _ in range(5):
        response = await client.post(
            "/api/auth/login", json={"username": "admin", "password": "wrong"}
        )
        assert response.status_code == 401
    response = await client.post(
        "/api/auth/login", json={"username": "admin", "password": "admin-password"}
    )
    assert response.status_code == 423
    assert "locked" in response.json()["detail"].lower()


async def test_lockout_helpers_are_per_username_and_ip():
    clear_failed_logins("someone", "1.2.3.4")
    assert not is_locked_out("someone", "1.2.3.4")
    for _ in range(5):
        record_failed_login("someone", "1.2.3.4")
    assert is_locked_out("someone", "1.2.3.4")
    assert not is_locked_out("someone", "5.6.7.8")
    clear_failed_logins("someone", "1.2.3.4")
    assert not is_locked_out("someone", "1.2.3.4")


async def test_disabled_user_cannot_login(client: AsyncClient, seeded_db):
    seeded_db.add(
        User(
            username="disabled",
            email="d@example.com",
            password_hash=hash_password("password123"),
            role="auditor",
            is_active=False,
        )
    )
    await seeded_db.commit()
    response = await client.post(
        "/api/auth/login", json={"username": "disabled", "password": "password123"}
    )
    assert response.status_code == 403


async def test_logout_clears_session(admin_client: AsyncClient):
    response = await admin_client.post("/api/auth/logout")
    assert response.status_code == 200
    response = await admin_client.get("/api/auth/me")
    assert response.status_code == 401


async def test_change_password_roundtrip(admin_client: AsyncClient):
    response = await admin_client.post(
        "/api/auth/change-password",
        json={"current_password": "admin-password", "new_password": "a-new-password-1"},
    )
    assert response.status_code == 200, response.text
    await admin_client.post("/api/auth/logout")
    response = await admin_client.post(
        "/api/auth/login", json={"username": "admin", "password": "a-new-password-1"}
    )
    assert response.status_code == 200


async def test_change_password_rejects_wrong_current(admin_client: AsyncClient):
    response = await admin_client.post(
        "/api/auth/change-password",
        json={"current_password": "wrong", "new_password": "a-new-password-1"},
    )
    assert response.status_code == 400


async def test_session_token_roundtrip():
    token = create_session_token(user_id=7, username="alice", role="admin", lifetime_minutes=5)
    claims = decode_session_token(token)
    assert claims is not None
    assert claims["sub"] == "7"
    assert claims["role"] == "admin"
    assert decode_session_token(token + "x") is None


async def test_password_hashing_uses_bcrypt():
    digest = hash_password("hunter2hunter2")
    assert digest.startswith("$2b$") or digest.startswith("$2a$")
    assert verify_password("hunter2hunter2", digest)
    assert not verify_password("wrong", digest)


async def test_me_requires_authentication(client: AsyncClient):
    response = await client.get("/api/auth/me")
    assert response.status_code == 401


async def test_setup_status_and_one_time_setup(engine, session_maker):
    from app.db import get_db

    async def _override():
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_db] = _override
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        response = await ac.get("/api/setup/status")
        assert response.status_code == 200
        assert response.json() == {"needs_setup": True}
        created = await ac.post(
            "/api/setup",
            json={"username": "first-admin", "password": "initial-password-1"},
        )
        assert created.status_code == 201, created.text
        assert created.json()["role"] == "admin"
        again = await ac.post(
            "/api/setup",
            json={"username": "second-admin", "password": "initial-password-1"},
        )
        assert again.status_code == 409
    app.dependency_overrides.clear()


async def test_login_records_last_login(client: AsyncClient):
    """The users screen shows "last sign-in"; every successful login must stamp it."""
    first = await client.post(
        "/api/auth/login", json={"username": "admin", "password": "admin-password"}
    )
    assert first.status_code == 200, first.text
    me = (await client.get("/api/auth/me")).json()
    assert me["last_login_at"] is not None
    users = (await client.get("/api/users")).json()
    admin = next(user for user in users if user["username"] == "admin")
    assert admin["last_login_at"] == me["last_login_at"]


async def test_dashboard_is_for_admins_and_auditors_only(client: AsyncClient, seeded_db):
    """SPEC roles: a reviewer sees own reviews and own profile, so the dashboard endpoint is
    admin/auditor only and the router sends a reviewer to /reviews before the view mounts.
    The view used to draw an endless skeleton on this 403 (0.9.1: it shows the error instead)."""
    assert (await client.get("/api/dashboard")).status_code == 401
    admin = await client.post(
        "/api/auth/login", json={"username": "admin", "password": "admin-password"}
    )
    assert admin.status_code == 200, admin.text
    assert (await client.get("/api/dashboard")).status_code == 200
    for role in ("auditor", "reviewer"):
        seeded_db.add(
            User(
                username=role,
                email=f"{role}@example.com",
                password_hash=hash_password(f"{role}-password"),
                role=role,
            )
        )
    await seeded_db.commit()
    auditor = await client.post(
        "/api/auth/login", json={"username": "auditor", "password": "auditor-password"}
    )
    assert auditor.status_code == 200, auditor.text
    assert (await client.get("/api/dashboard")).status_code == 200
    reviewer = await client.post(
        "/api/auth/login", json={"username": "reviewer", "password": "reviewer-password"}
    )
    assert reviewer.status_code == 200, reviewer.text
    denied = await client.get("/api/dashboard")
    assert denied.status_code == 403
    assert denied.json() == {"detail": "Insufficient permissions"}
