"""Test fixtures: isolated SQLite file DB, seeded admin, async client."""

from __future__ import annotations

import os
import shutil
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.core.security as security_module
from app.core.security import hash_password
from app.db import Base, create_engine_for
from app.main import app
from app.models.user import User

TEST_DB_PATH: Path | None = None


@pytest.fixture(scope="session")
def test_database_url() -> str | None:
    """Postgres parity: run the whole suite against ``SIA_TEST_DATABASE_URL`` when set.

    The URL must name a *dedicated throwaway database* (``sia_test`` in the verification block),
    never the app's own database — the ``engine`` fixture drops and recreates every table per
    test. Unset → the SQLite file database as before.
    """
    return os.environ.get("SIA_TEST_DATABASE_URL")


@pytest.fixture(autouse=True)
def clear_login_lockouts():
    """Lockout state is process-global; reset it around every test."""
    security_module._LOCKOUTS.clear()
    yield
    security_module._LOCKOUTS.clear()


@pytest.fixture(autouse=True)
def stub_outbound_resolution(monkeypatch):
    """Keep the SSRF guard from touching DNS: every host resolves to a public address.

    Tests must never depend on the network. ``allow_private_urls`` stays at its production
    default so the *scheme* rule (http refused, https allowed) is still exercised; the guard's
    own tests override this fixture with the addresses they need.
    """
    from app.core import net

    monkeypatch.setattr(net, "_resolve_all", lambda host: ("8.8.8.8",))
    net.clear_resolution_cache()
    yield
    net.clear_resolution_cache()


@pytest.fixture(scope="session")
def test_db_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Create a dedicated database file for this test session."""
    path = tmp_path_factory.mktemp("data") / "test.db"
    global TEST_DB_PATH
    TEST_DB_PATH = path
    return path


@pytest.fixture(autouse=True)
def isolated_media_dir(monkeypatch, tmp_path: Path):
    """Point SIA_MEDIA_DIR at a throwaway directory so evidence files never outlive a test.

    The evidence service reads ``get_settings().media_dir`` at call time and the settings
    object is cached process-wide, so patch the setting attribute directly; files land under
    ``tmp_path`` and vanish with it.
    """
    media_root = tmp_path / "media"
    media_root.mkdir()
    from app.core.settings import get_settings

    monkeypatch.setattr(get_settings(), "media_dir", str(media_root))
    yield
    shutil.rmtree(media_root, ignore_errors=True)


@pytest_asyncio.fixture
async def engine(test_db_path: Path, test_database_url: str | None):
    """Fresh engine + schema per test (SQLite file, or the throwaway Postgres database)."""
    if test_database_url:
        engine = create_engine_for(test_database_url)
        async with engine.begin() as conn:
            # ``drop_all`` cannot order a DROP across the app's foreign-key cycles on Postgres
            # (the circular FKs are unnamed), so reset the whole schema instead — also faster
            # than dropping/recreating ~40 tables per test.
            await conn.execute(text("DROP SCHEMA public CASCADE"))
            await conn.execute(text("CREATE SCHEMA public"))
            await conn.run_sync(Base.metadata.create_all)
        yield engine
        await engine.dispose()
        return
    test_db_path.unlink(missing_ok=True)
    engine = create_engine_for(f"sqlite+aiosqlite:///{test_db_path}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def session_maker(engine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


@pytest_asyncio.fixture
async def db(session_maker) -> AsyncIterator[AsyncSession]:
    """Transactional session rolled back after each test."""
    async with session_maker() as session:
        yield session
        await session.rollback()


@pytest_asyncio.fixture
async def seeded_db(session_maker) -> AsyncIterator[AsyncSession]:
    """Session seeded with the default admin user."""
    async with session_maker() as session:
        session.add(
            User(
                username="admin",
                email="admin@example.com",
                password_hash=hash_password("admin-password"),
                role="admin",
                is_active=True,
            )
        )
        await session.commit()
        yield session
        await session.rollback()


@pytest_asyncio.fixture
async def client(engine, seeded_db) -> AsyncIterator[AsyncClient]:
    """HTTP client bound to the app with the seeded database."""
    import app.db as db_module

    original_factory = db_module.SessionLocal
    db_module.SessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async def _override():
        async with db_module.SessionLocal() as session:
            yield session

    app.dependency_overrides.clear()
    from app.db import get_db

    app.dependency_overrides[get_db] = _override
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac
    app.dependency_overrides.clear()
    db_module.SessionLocal = original_factory


async def login(ac: AsyncClient, username: str = "admin", password: str = "admin-password") -> dict:
    """Log in and return the user payload."""
    response = await ac.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return response.json()


@pytest_asyncio.fixture
async def admin_client(client: AsyncClient) -> AsyncIterator[AsyncClient]:
    """Authenticated admin client."""
    await login(client)
    yield client


@pytest_asyncio.fixture
async def auditor_client(
    client: AsyncClient, seeded_db: AsyncSession
) -> AsyncIterator[AsyncClient]:
    """Authenticated auditor client."""
    seeded_db.add(
        User(
            username="auditor",
            email="auditor@example.com",
            password_hash=hash_password("auditor-password"),
            role="auditor",
        )
    )
    await seeded_db.commit()
    await login(client, "auditor", "auditor-password")
    yield client


@pytest_asyncio.fixture
async def reviewer_client(
    client: AsyncClient, seeded_db: AsyncSession
) -> AsyncIterator[AsyncClient]:
    """Authenticated reviewer client."""
    seeded_db.add(
        User(
            username="reviewer",
            email="reviewer@example.com",
            password_hash=hash_password("reviewer-password"),
            role="reviewer",
        )
    )
    await seeded_db.commit()
    await login(client, "reviewer", "reviewer-password")
    yield client


@pytest.fixture
def sample_csv() -> str:
    """Small CSV payload matching the default mapping."""
    return (
        "id,name,email,manager,department,groups\n"
        "1001,Alice Example,alice@example.com,,Engineering,admins;developers\n"
        "1002,Bob Example,bob@example.com,alice@example.com,Engineering,developers\n"
        "1003,Cara Example,cara@example.com,alice@example.com,Sales,sales\n"
    )


@pytest.fixture
def file_source_payload() -> dict:
    """Valid create payload for a delimited-file source."""
    return {
        "name": "Employees",
        "description": "HR employee feed",
        "source_type": "delimited_file",
        "is_authoritative": True,
        "connector_config": {
            "delimiter": ",",
            "has_header": True,
            "encoding": "utf-8",
            "skip_lines": 0,
            "comment_char": "#",
            "multi_value_sep": ";",
            "columns": ["id", "name", "email", "manager", "department", "groups"],
            "mapping": {
                "native_id": "id",
                "account_name": "name",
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
        "delete_guard_percent": 10,
    }
