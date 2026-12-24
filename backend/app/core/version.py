"""Single source of truth for the application version.

The installed package metadata is authoritative; a direct ``pyproject.toml`` read covers
containers that install dependencies without the project itself (``--no-install-project``).
"""

from __future__ import annotations

import tomllib
from importlib import metadata
from pathlib import Path
from typing import Any

FALLBACK_VERSION = "0.5.0"
DISTRIBUTION = "simplified-iam-backend"


def _pyproject_version() -> str | None:
    """Read ``[project] version`` from the pyproject.toml next to the ``app`` package."""
    path = Path(__file__).resolve().parent.parent.parent / "pyproject.toml"
    try:
        data: dict[str, Any] = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    version = (data.get("project") or {}).get("version")
    return str(version) if version else None


def get_version() -> str:
    """Return the application version (package metadata, then pyproject, then fallback)."""
    try:
        return metadata.version(DISTRIBUTION)
    except metadata.PackageNotFoundError:
        return _pyproject_version() or FALLBACK_VERSION


__all__ = ["DISTRIBUTION", "FALLBACK_VERSION", "get_version"]
