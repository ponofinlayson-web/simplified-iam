"""Service layer. ``requests_service`` is the access-request namespace (Phase H run 2)."""

from __future__ import annotations

from typing import Any


def __getattr__(name: str) -> Any:
    if name == "requests_service":
        from app.services.requests import requests_service

        return requests_service
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = ["requests_service"]
