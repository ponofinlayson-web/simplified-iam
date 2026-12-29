"""Security headers on every response (API and any SPA-served path)."""

from __future__ import annotations

from httpx import AsyncClient

from app.core.settings import get_settings

EXPECTED = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; "
    "style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; "
    "frame-ancestors 'none'; base-uri 'self'; form-action 'self'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "X-Frame-Options": "DENY",
}


async def test_headers_on_api_response(client: AsyncClient) -> None:
    response = await client.get("/api/health")
    assert response.status_code == 200
    for name, value in EXPECTED.items():
        assert response.headers.get(name) == value, name


async def test_headers_on_spa_path(client: AsyncClient) -> None:
    response = await client.get("/")
    for name, value in EXPECTED.items():
        assert response.headers.get(name) == value, name


async def test_hsts_only_when_enabled_and_secure(client: AsyncClient, monkeypatch) -> None:
    monkeypatch.setattr(get_settings(), "hsts_enabled", True, raising=False)
    # Plain http request: no HSTS (only sent when secure / behind a proxy).
    response = await client.get("/api/health")
    assert "Strict-Transport-Security" not in response.headers

    secure = await client.get("/api/health", headers={"x-forwarded-proto": "https"})
    assert secure.headers["Strict-Transport-Security"] == "max-age=31536000; includeSubDomains"


async def test_hsts_off(client: AsyncClient, monkeypatch) -> None:
    monkeypatch.setattr(get_settings(), "hsts_enabled", False, raising=False)
    response = await client.get("/api/health", headers={"x-forwarded-proto": "https"})
    assert "Strict-Transport-Security" not in response.headers
