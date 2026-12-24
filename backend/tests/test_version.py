"""Release hygiene: /api/health and /api/settings report the installed package version."""

from __future__ import annotations

import re
from importlib import metadata
from pathlib import Path

import pytest
from httpx import AsyncClient

import app.core.version as version_module
from app.core.version import DISTRIBUTION, get_version

PYPROJECT = Path(__file__).resolve().parent.parent / "pyproject.toml"
PACKAGE_JSON = Path(__file__).resolve().parent.parent.parent / "frontend" / "package.json"


def _pyproject_version() -> str:
    match = re.search(r'^version\s*=\s*"([^"]+)"', PYPROJECT.read_text(encoding="utf-8"), re.M)
    assert match, "pyproject.toml has no version"
    return match.group(1)


def _frontend_version() -> str:
    match = re.search(r'"version"\s*:\s*"([^"]+)"', PACKAGE_JSON.read_text(encoding="utf-8"))
    assert match, "frontend/package.json has no version"
    return match.group(1)


async def test_health_reports_package_version(admin_client: AsyncClient) -> None:
    """/api/health must agree with the installed distribution, not a hardcoded string."""
    response = await admin_client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["version"] == metadata.version(DISTRIBUTION)


async def test_settings_reports_the_same_version(admin_client: AsyncClient) -> None:
    """The Settings page and health endpoint must never disagree."""
    settings = await admin_client.get("/api/settings")
    health = await admin_client.get("/api/health")
    assert settings.json()["version"] == health.json()["version"] == get_version()


def test_versions_are_in_sync_across_the_repo() -> None:
    """Backend package, frontend package and the app constant are the same release."""
    installed = get_version()
    assert installed == _pyproject_version()
    assert installed == _frontend_version()


def test_version_falls_back_to_pyproject(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without installed metadata (bare container) the pyproject version is used."""

    def _missing(name: str) -> str:
        raise metadata.PackageNotFoundError(name)

    monkeypatch.setattr(version_module.metadata, "version", _missing)
    assert get_version() == _pyproject_version()


def test_version_falls_back_to_constant(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """No metadata and no readable pyproject → the documented fallback."""
    monkeypatch.setattr(version_module, "_pyproject_version", lambda: None)

    def _missing(name: str) -> str:
        raise metadata.PackageNotFoundError(name)

    monkeypatch.setattr(version_module.metadata, "version", _missing)
    assert get_version() == version_module.FALLBACK_VERSION
