"""Connector registry: config validation + test-connection dispatch per source type."""

from __future__ import annotations

from typing import Any

from app.schemas.source import DelimitedFileConfig
from app.services.connectors.delimited_file import FileParseError


class ConnectorError(ValueError):
    """Raised when connector configuration is invalid or a test fails."""


def validate_config(source_type: str, connector_config: dict[str, Any]) -> None:
    """Validate connector configuration for a source type (raises ConnectorError)."""
    if source_type == "delimited_file":
        try:
            DelimitedFileConfig.model_validate(connector_config)
        except Exception as exc:
            raise ConnectorError(str(exc)) from exc
        return
    if source_type in {"ldap", "entra", "web_api"}:
        raise ConnectorError(f"Connector type '{source_type}' is not available until a later phase")
    raise ConnectorError(f"Unknown source type '{source_type}'")


async def test_connection(source_type: str, connector_config: dict[str, Any]) -> dict[str, Any]:
    """Run a validation check for a source configuration."""
    validate_config(source_type, connector_config)
    return {"ok": True, "message": "Configuration is valid", "checked": source_type}


__all__ = ["ConnectorError", "FileParseError", "test_connection", "validate_config"]
