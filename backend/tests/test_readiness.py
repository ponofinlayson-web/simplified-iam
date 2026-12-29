"""Production-readiness endpoint: keys, status vocabulary and dev/production states."""

from __future__ import annotations

from httpx import AsyncClient

from app.core.security import hash_password
from app.core.settings import get_settings
from app.models.user import User

EXPECTED_KEYS = {
    "secret_key",
    "secrets_encrypted",
    "production_env",
    "postgres_database",
    "admin_password",
    "private_urls_disabled",
    "ldap_plaintext_off",
    "scheduler_single",
    "metrics_token",
    "hsts_on",
    "https",
    "last_backup",
}


def _by_key(items: list[dict]) -> dict[str, dict]:
    return {item["key"]: item for item in items}


async def test_readiness_returns_all_checks(admin_client: AsyncClient) -> None:
    response = await admin_client.get("/api/settings/readiness")
    assert response.status_code == 200, response.text
    items = response.json()
    by_key = _by_key(items)
    assert set(by_key) == EXPECTED_KEYS
    for item in items:
        assert item["status"] in {"pass", "warn", "fail"}
        assert item["label"] and item["detail"]


async def test_readiness_is_admin_only(client: AsyncClient) -> None:
    # Not authenticated.
    assert (await client.get("/api/settings/readiness")).status_code == 401


async def test_dev_reports_warn_not_fail(admin_client: AsyncClient) -> None:
    """Development is not production, so the production gates are warnings."""
    by_key = _by_key((await admin_client.get("/api/settings/readiness")).json())
    assert by_key["production_env"]["status"] == "warn"
    assert by_key["postgres_database"]["status"] == "warn"
    assert by_key["secret_key"]["status"] == "warn"
    assert by_key["admin_password"]["status"] == "pass"  # seeded admin is not "admin"


async def test_production_default_secret_is_fail(admin_client: AsyncClient, monkeypatch) -> None:
    monkeypatch.setattr(get_settings(), "env", "production", raising=False)
    by_key = _by_key((await admin_client.get("/api/settings/readiness")).json())
    assert by_key["secret_key"]["status"] == "fail"


async def test_production_default_admin_password_is_fail(
    admin_client: AsyncClient, monkeypatch, seeded_db
) -> None:
    seeded_db.add(
        User(
            username="weakadmin",
            email="weak@example.com",
            password_hash=hash_password("admin"),
            role="admin",
        )
    )
    await seeded_db.commit()
    monkeypatch.setattr(get_settings(), "env", "production", raising=False)
    by_key = _by_key((await admin_client.get("/api/settings/readiness")).json())
    assert by_key["admin_password"]["status"] == "fail"
