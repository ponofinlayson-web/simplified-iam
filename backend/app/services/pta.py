"""Pass-through authentication (PTA) against an LDAP directory.

Flow
----
1. Bind with the **service account** and search for the user entry by the profile's
   username attribute (RFC 4515 escaped — raw input is never concatenated).
2. Exactly one entry → take its DN. Zero or several → fail with a generic message.
3. **Bind as the user** with the resolved DN + supplied password. The service account is
   never used for the user bind.
4. Any LDAP/socket error becomes a generic failure; no detail leaks to the caller.

Lockout counting is handled by the caller (``routers.auth``) so it works the same for
local and directory passwords.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any

import ldap3
from ldap3.core.exceptions import LDAPException, LDAPInvalidCredentialsResult
from ldap3.utils.conv import escape_filter_chars

from app.schemas.source import LDAPConfig
from app.services.connectors.ldap_directory import _first, open_connection

logger = logging.getLogger("simplified-iam.pta")

GENERIC_FAILURE = "Invalid username or password"


class PTAError(RuntimeError):
    """Raised when pass-through authentication cannot be completed."""


@dataclass
class PTAResult:
    """Outcome of a successful directory bind."""

    username: str
    dn: str
    email: str | None = None
    display_name: str | None = None
    attributes: dict[str, Any] | None = None


def build_user_filter(username: str, account_attr: str) -> str:
    """Build a safe equality filter for a username (RFC 4515 escaping)."""
    attribute = (account_attr or "uid").strip() or "uid"
    escaped = escape_filter_chars(username.strip())
    return f"({attribute}={escaped})"


def _connect(config: LDAPConfig, *, user: str, password: str | None) -> ldap3.Connection:
    """Open a connection through the shared helper with a specific bind identity.

    ``open_connection`` builds the Server/TLS objects and performs the StartTLS upgrade
    *before* any bind, so a user password is never sent on a non-upgraded connection.
    """
    try:
        return open_connection(config, password, user=user)
    except ValueError as exc:
        raise PTAError(str(exc)) from exc


def _resolve_dn_sync(
    config: LDAPConfig, username: str, account_attr: str, secret: str | None
) -> dict[str, Any] | None:
    """Blocking service-bind + search. Returns entry attributes or None (no/ambiguous)."""
    connection = _connect(config, user=config.bind_dn, password=secret)
    try:
        if not connection.bind():
            raise PTAError("Directory service bind failed")
        connection.search(
            search_base=config.base_dn,
            search_filter=build_user_filter(username, account_attr),
            search_scope=ldap3.SUBTREE,
            attributes=["*", "memberOf"],
            size_limit=2,
        )
        entries = connection.entries
        if len(entries) != 1:
            return None
        entry = entries[0]
        return {
            "dn": entry.entry_dn,
            "attributes": dict(entry.entry_attributes_as_dict),
        }
    finally:
        try:
            connection.unbind()
        except Exception:  # pragma: no cover - best effort cleanup
            logger.debug("LDAP unbind failed", exc_info=True)


def _bind_as_user_sync(config: LDAPConfig, dn: str, password: str) -> bool:
    """Blocking user bind. True only when the directory accepted the credentials."""
    connection = _connect(config, user=dn, password=password)
    try:
        return bool(connection.bind())
    except LDAPInvalidCredentialsResult:
        return False
    finally:
        try:
            connection.unbind()
        except Exception:  # pragma: no cover - best effort cleanup
            logger.debug("LDAP unbind failed", exc_info=True)


def _to_result(username: str, entry: dict[str, Any]) -> PTAResult:
    attributes = entry.get("attributes") or {}
    return PTAResult(
        username=username,
        dn=str(entry.get("dn") or ""),
        email=_first(attributes.get("mail")) or _first(attributes.get("userPrincipalName")),
        display_name=_first(attributes.get("displayName"))
        or _first(attributes.get("cn"))
        or username,
        attributes=attributes,
    )


async def authenticate(
    config: dict[str, Any],
    secret: str | None,
    username: str,
    password: str,
    *,
    account_attr: str | None = None,
) -> PTAResult:
    """Authenticate a user against the directory; raises PTAError on any failure."""
    if not username or not password:
        raise PTAError(GENERIC_FAILURE)
    try:
        parsed = LDAPConfig.model_validate(config)
    except Exception as exc:  # invalid stored config
        raise PTAError("Directory connection is misconfigured") from exc
    attribute = account_attr or parsed.account_attr
    try:
        entry = await asyncio.to_thread(_resolve_dn_sync, parsed, username, attribute, secret)
        if entry is None:
            raise PTAError(GENERIC_FAILURE)
        ok = await asyncio.to_thread(_bind_as_user_sync, parsed, str(entry["dn"]), password)
    except PTAError:
        raise
    except LDAPException as exc:
        logger.info("PTA directory error for %r: %s", username, exc.__class__.__name__)
        raise PTAError(GENERIC_FAILURE) from exc
    except (OSError, ValueError) as exc:
        logger.info("PTA connection error for %r: %s", username, exc.__class__.__name__)
        raise PTAError(GENERIC_FAILURE) from exc
    if not ok:
        raise PTAError(GENERIC_FAILURE)
    return _to_result(username, entry)


async def probe(config: dict[str, Any], secret: str | None) -> dict[str, Any]:
    """Service-bind probe used by the profile editor's "Test directory" action."""
    try:
        parsed = LDAPConfig.model_validate(config)
        result = await asyncio.to_thread(_resolve_dn_sync, parsed, "*", parsed.account_attr, secret)
    except LDAPException as exc:
        raise PTAError("Directory unreachable") from exc
    return {"ok": True, "bind_dn": parsed.bind_dn, "sample": result is not None}


__all__ = [
    "GENERIC_FAILURE",
    "PTAError",
    "PTAResult",
    "authenticate",
    "build_user_filter",
    "probe",
]
