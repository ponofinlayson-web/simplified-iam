"""Prometheus metrics endpoint: exposition shape, bounded labels, token and disable switch."""

from __future__ import annotations

import re

from httpx import AsyncClient

from app.core.settings import get_settings


async def test_exposition_parses(admin_client: AsyncClient) -> None:
    response = await admin_client.get("/metrics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    body = response.text
    assert "# HELP sia_http_requests_total" in body
    assert "# TYPE sia_http_requests_total counter" in body
    assert "# TYPE sia_http_request_duration_seconds histogram" in body
    assert 'sia_build_info{version="' in body
    assert "sia_identities" in body
    assert "sia_accounts" in body
    assert "python_gc_collections_total{generation=" in body
    # Sample line shapes.
    assert re.search(r"^sia_identities \d+$", body, re.M)
    assert re.search(r'^sia_build_info\{version="[^"]+"\} 1$', body, re.M)


async def test_route_labels_are_templates(admin_client: AsyncClient) -> None:
    await admin_client.get("/api/identities/999")  # 404, but the route template is recorded
    body = (await admin_client.get("/metrics")).text
    assert 'route="/api/identities/{identity_id}"' in body
    assert 'route="/api/identities/999"' not in body


async def test_unknown_paths_do_not_explode_cardinality(admin_client: AsyncClient) -> None:
    for index in range(3):
        await admin_client.get(f"/definitely-unknown-{index}")
    body = (await admin_client.get("/metrics")).text
    # Every unknown path collapses to one label, never the raw path. Non-API paths are served
    # by the SPA fallback route, so they share its single template rather than a unique label.
    assert 'route="/definitely-unknown-0"' not in body
    assert 'route="/{full_path:path}"' in body


async def test_token_enforced_when_set(admin_client: AsyncClient, monkeypatch) -> None:
    monkeypatch.setattr(get_settings(), "metrics_token", "s3cret-token", raising=False)
    denied = await admin_client.get("/metrics")
    assert denied.status_code == 401
    allowed = await admin_client.get("/metrics", headers={"Authorization": "Bearer s3cret-token"})
    assert allowed.status_code == 200


async def test_disabled_returns_404(admin_client: AsyncClient, monkeypatch) -> None:
    monkeypatch.setattr(get_settings(), "metrics_enabled", False, raising=False)
    response = await admin_client.get("/metrics")
    assert response.status_code == 404
