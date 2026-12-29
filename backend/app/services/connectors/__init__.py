"""Connector registry: config validation + test-connection dispatch per source type."""

from __future__ import annotations

from typing import Any

from app.core.net import OutboundURLBlocked
from app.schemas.source import CONNECTOR_CONFIG_MODELS
from app.services.connectors.delimited_file import FileParseError
from app.services.connectors.entra import EntraConnectorError
from app.services.connectors.entra import fetch as entra_fetch
from app.services.connectors.entra import validate as entra_validate
from app.services.connectors.google_auth import GoogleWorkspaceConnectorError
from app.services.connectors.google_workspace import fetch as google_fetch
from app.services.connectors.google_workspace import validate as google_validate
from app.services.connectors.ldap_directory import LDAPConnectorError
from app.services.connectors.ldap_directory import fetch as ldap_fetch
from app.services.connectors.ldap_directory import validate as ldap_validate
from app.services.connectors.scim import ScimConnectorError
from app.services.connectors.scim import fetch as scim_fetch
from app.services.connectors.scim import validate as scim_validate
from app.services.connectors.web_api import WebApiConnectorError
from app.services.connectors.web_api import fetch as web_api_fetch
from app.services.connectors.web_api import validate as web_api_validate


class ConnectorError(ValueError):
    """Raised when connector configuration is invalid or a test fails."""


def validate_config(
    source_type: str, connector_config: dict[str, Any], secret: str | None = None
) -> None:
    """Validate connector configuration for a source type (raises ConnectorError)."""
    model = CONNECTOR_CONFIG_MODELS.get(source_type)
    if model is None:
        raise ConnectorError(f"Unknown source type '{source_type}'")
    try:
        model.model_validate(connector_config)
    except Exception as exc:
        raise ConnectorError(_pydantic_message(exc)) from exc


def _pydantic_message(exc: Exception) -> str:
    """Flatten a pydantic validation error into a single readable line."""
    errors = getattr(exc, "errors", None)
    if callable(errors):
        parts = []
        for item in errors():
            location = ".".join(str(piece) for piece in item.get("loc", ()))
            message = item.get("msg", "")
            parts.append(f"{location}: {message}" if location else message)
        if parts:
            return "; ".join(parts)
    return str(exc).replace("\n", " ")[:500]


async def test_connection(
    source_type: str, connector_config: dict[str, Any], secret: str | None = None
) -> dict[str, Any]:
    """Run a live validation check for a source configuration.

    File sources are validated structurally (nothing to dial); directory sources are
    probed with a service bind plus a one-entry search.
    """
    validate_config(source_type, connector_config, secret)
    if source_type == "ldap":
        try:
            return await ldap_validate(connector_config, secret)
        except LDAPConnectorError as exc:
            raise ConnectorError(str(exc)) from exc
    if source_type == "entra":
        try:
            return await entra_validate(connector_config, secret)
        except EntraConnectorError as exc:
            raise ConnectorError(str(exc)) from exc
        except OutboundURLBlocked as exc:
            raise ConnectorError(str(exc)) from exc
    if source_type == "web_api":
        try:
            return await web_api_validate(connector_config, secret)
        except WebApiConnectorError as exc:
            raise ConnectorError(str(exc)) from exc
        except OutboundURLBlocked as exc:
            raise ConnectorError(str(exc)) from exc
    if source_type == "scim":
        try:
            return await scim_validate(connector_config, secret)
        except ScimConnectorError as exc:
            raise ConnectorError(str(exc)) from exc
        except OutboundURLBlocked as exc:
            raise ConnectorError(str(exc)) from exc
    if source_type == "google_workspace":
        try:
            return await google_validate(connector_config, secret)
        except (GoogleWorkspaceConnectorError, OutboundURLBlocked) as exc:
            raise ConnectorError(str(exc)) from exc
    return {"ok": True, "message": "Configuration is valid", "checked": source_type}


async def fetch_snapshot(
    source_type: str,
    connector_config: dict[str, Any],
    secret: str | None = None,
    *,
    delta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Fetch a snapshot from a connector (never inside a DB transaction).

    ``delta`` carries the stored delta state (link / watermark / cookie); when present the
    connector fetches only changed records and returns the new state in the payload's
    ``delta`` key. A ``delta`` of ``None`` means the connector never enters its delta path.
    """
    if source_type == "ldap":
        try:
            snapshot = await ldap_fetch(connector_config, secret, delta=delta)
        except LDAPConnectorError as exc:
            raise ConnectorError(str(exc)) from exc
        return {
            "accounts": list(snapshot.accounts),
            "entitlements": list(snapshot.entitlements),
            "entries_skipped": snapshot.entries_skipped,
            "bind_account_skipped": snapshot.bind_account_skipped,
            "pages": snapshot.pages,
            "delta": snapshot.delta,
        }
    if source_type == "entra":
        try:
            snapshot = await entra_fetch(connector_config, secret, delta=delta)
        except EntraConnectorError as exc:
            raise ConnectorError(str(exc)) from exc
        except OutboundURLBlocked as exc:
            raise ConnectorError(str(exc)) from exc
        return {
            "accounts": list(snapshot.accounts),
            "entitlements": list(snapshot.entitlements),
            "entries_skipped": snapshot.entries_skipped,
            "pages": snapshot.pages,
            "app_roles": snapshot.app_roles,
            "directory_roles": snapshot.directory_roles,
            "membership_mode": snapshot.membership_mode,
            "membership_requests": snapshot.membership_requests,
            "delta": snapshot.delta,
        }
    if source_type == "web_api":
        try:
            snapshot = await web_api_fetch(connector_config, secret)
        except WebApiConnectorError as exc:
            raise ConnectorError(str(exc)) from exc
        except OutboundURLBlocked as exc:
            raise ConnectorError(str(exc)) from exc
        return {
            "accounts": list(snapshot.accounts),
            "entitlements": list(snapshot.entitlements),
            "entries_skipped": snapshot.entries_skipped,
            "pages": snapshot.pages,
            "entitlement_pages": snapshot.entitlement_pages,
        }
    if source_type == "scim":
        try:
            snapshot = await scim_fetch(connector_config, secret)
        except (ScimConnectorError, OutboundURLBlocked) as exc:
            raise ConnectorError(str(exc)) from exc
        return {
            "accounts": list(snapshot.accounts),
            "entitlements": list(snapshot.entitlements),
            "entries_skipped": snapshot.entries_skipped,
            "pages": snapshot.pages,
            "groups": snapshot.groups,
            "inactive_users": snapshot.inactive_users,
            "membership_mode": snapshot.membership_mode,
        }
    if source_type == "google_workspace":
        try:
            snapshot = await google_fetch(connector_config, secret)
        except (GoogleWorkspaceConnectorError, OutboundURLBlocked) as exc:
            raise ConnectorError(str(exc)) from exc
        return {
            "accounts": list(snapshot.accounts),
            "entitlements": list(snapshot.entitlements),
            "entries_skipped": snapshot.entries_skipped,
            "pages": snapshot.pages,
            "groups": snapshot.groups,
            "roles": snapshot.roles,
            "suspended": snapshot.suspended,
            "super_admins": snapshot.super_admins,
            "delegated_admins": snapshot.delegated_admins,
            "privileged_accounts": snapshot.privileged_accounts,
        }
    raise ConnectorError(f"Source type '{source_type}' does not support live aggregation")


__all__ = [
    "ConnectorError",
    "EntraConnectorError",
    "FileParseError",
    "GoogleWorkspaceConnectorError",
    "LDAPConnectorError",
    "ScimConnectorError",
    "WebApiConnectorError",
    "fetch_snapshot",
    "test_connection",
    "validate_config",
]
