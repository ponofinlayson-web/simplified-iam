"""LDAP v3 / Active Directory connector: paged aggregation of users and groups.

All ``ldap3`` calls are blocking, so they run through :func:`asyncio.to_thread`. The
connector never holds a database transaction: callers fetch the snapshot first and apply
it afterwards (see ``sync_service``).

Security notes
--------------
- The bind password is write-only and never logged.
- Usernames used in search filters are escaped with RFC 4515 rules; raw input is never
  concatenated into a filter.
- The service account is used for searches only. User binds (PTA) always use the user's
  own DN and password (see ``app.services.pta``).
"""

from __future__ import annotations

import asyncio
import logging
import ssl
from dataclasses import dataclass, field
from typing import Any

import ldap3
from ldap3.core.exceptions import LDAPException
from ldap3.utils.conv import escape_filter_chars

from app.core.settings import get_settings
from app.schemas.source import LDAPConfig
from app.services.connectors.delimited_file import MappedRecord

logger = logging.getLogger("simplified-iam.ldap")

DEFAULT_ACCOUNT_ATTRS = ("sAMAccountName", "uid", "userPrincipalName", "mail", "cn")
ATTRIBUTE_MAP: tuple[tuple[str, str], ...] = (
    ("display_name", "displayName"),
    ("first_name", "givenName"),
    ("last_name", "sn"),
    ("email", "mail"),
    ("department", "department"),
    ("title", "title"),
    ("location", "physicalDeliveryOfficeName"),
)
# Extra directory attributes copied verbatim onto the account record.
PASSTHROUGH_ATTRS = (
    "cn",
    "uid",
    "uidNumber",
    "gidNumber",
    "givenName",
    "sn",
    "mail",
    "userPrincipalName",
    "sAMAccountName",
    "distinguishedName",
    "memberOf",
    "department",
    "title",
    "physicalDeliveryOfficeName",
    "accountStatus",
    "manager",
)


class LDAPConnectorError(ValueError):
    """Raised when an LDAP connection, bind or search fails (message is user-facing)."""


class LDAPStartTLSError(LDAPConnectorError):
    """Raised when the server refuses the StartTLS upgrade (never falls back to plain)."""


def _tls_configuration(config: LDAPConfig) -> ldap3.Tls:
    """Build the ldap3 TLS object: configured CA (path or inline PEM) or system trust.

    ``ca_certs_data`` must be a *str*: ldap3 forwards it to ``ssl.create_default_context``
    which rejects bytes with "cadata does not contain a certificate".
    """
    if config.tls_ca_pem:
        pem = config.tls_ca_pem.strip()
        if "-----BEGIN" in pem:
            ca_certs_data: str | None = pem
            ca_certs_path = None
        else:
            ca_certs_data = None
            ca_certs_path = pem
    else:
        ca_certs_data = None
        ca_certs_path = None
    return ldap3.Tls(
        validate=ssl.CERT_REQUIRED if config.tls_verify else ssl.CERT_NONE,
        ca_certs_path=ca_certs_path,
        ca_certs_data=ca_certs_data,
    )


def open_connection(
    config: LDAPConfig | dict[str, Any], password: str | None, *, user: str | None = None
) -> ldap3.Connection:
    """Open a connection and bring it to the "ready to bind" state.

    This is the **single** connect path for both sync and PTA so the two can never drift:

    - LDAPS: the socket is TLS from the first byte.
    - StartTLS: a plain socket is opened and upgraded with ``start_tls()`` **before** any
      bind. If the server refuses the upgrade this raises :class:`LDAPStartTLSError` and
      no bind is ever attempted — there is deliberately no plaintext fallback.
    - Plain: allowed only outside production (enforced by ``check_transport_allowed``).

    ``user``/``password`` are the bind identity; PTA passes the resolved user DN + the
    user's password here so the bind happens on the already-upgraded connection.
    Raises before returning when the transport cannot be established securely.
    """
    if not isinstance(config, LDAPConfig):
        config = LDAPConfig.model_validate(config)
    if user is None and not (password or "").strip():
        raise LDAPConnectorError("bind password is required")
    settings = get_settings()
    config.check_transport_allowed(env=settings.env, allow_plaintext=settings.ldap_allow_plaintext)
    host = config.resolved_host()
    if not host:
        raise LDAPConnectorError("LDAP host could not be determined from url/host")
    ldaps = config.resolved_tls()
    server = ldap3.Server(
        host,
        port=config.resolved_port(),
        use_ssl=ldaps,
        connect_timeout=settings.ldap_connect_timeout_seconds,
        tls=_tls_configuration(config),
        get_info=ldap3.NONE,
    )
    connection = ldap3.Connection(
        server,
        user=user or config.bind_dn,
        password=password or "",
        lazy=False,
        raise_exceptions=True,
        receive_timeout=settings.ldap_timeout_seconds,
    )
    if ldaps or not config.start_tls:
        return connection
    # StartTLS: open the plain socket, upgrade it, and only then allow a bind.
    if not connection.open():
        raise LDAPConnectorError(f"Could not open a connection to {host}")
    try:
        started = connection.start_tls()
    except LDAPException as exc:
        _safe_unbind(connection)
        raise LDAPStartTLSError(
            "Directory does not support StartTLS (upgrade refused); refusing to fall back "
            "to a plaintext connection"
        ) from exc
    if not started:
        _safe_unbind(connection)
        raise LDAPStartTLSError(
            "Directory does not support StartTLS (upgrade refused); refusing to fall back "
            "to a plaintext connection"
        )
    return connection


def bind_connection(connection: ldap3.Connection) -> None:
    """Bind an opened connection, raising a clear error on failure."""
    if not connection.bind():
        raise LDAPConnectorError("Service account bind failed: check the bind DN and password")


@dataclass
class LDAPSnapshot:
    """Result of one directory fetch: accounts plus the entitlement catalog."""

    accounts: list[MappedRecord] = field(default_factory=list)
    entitlements: list[dict[str, Any]] = field(default_factory=list)
    entries_skipped: int = 0
    bind_account_skipped: int = 0
    pages: int = 0
    # Phase O2: delta counters + the new watermark / cookie to persist.
    delta: dict[str, Any] = field(default_factory=dict)


DIRSYNC_CONTROL_OID = "1.2.840.113556.1.4.841"
MODIFY_TIMESTAMP_ATTR = "modifyTimestamp"
USN_CHANGED_ATTR = "uSNChanged"


def _scope_value(scope: str) -> str:
    return {"subtree": ldap3.SUBTREE, "one": ldap3.LEVEL, "base": ldap3.BASE}.get(
        scope, ldap3.SUBTREE
    )


def _first(value: Any) -> str | None:
    """Normalize an ldap3 attribute value (list | str | bytes) to a string."""
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        if not value:
            return None
        value = value[0]
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    text = str(value).strip()
    return text or None


def _as_list(value: Any) -> list[str]:
    """Normalize a possibly multi-valued attribute to a list of strings."""
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value if str(item).strip()]
    text = str(value).strip()
    return [text] if text else []


def dn_to_cn(dn: str) -> str:
    """Extract the first RDN value of a DN (``cn=admins,ou=groups,…`` → ``admins``).

    Quoted values (``cn="Doe, Jane",…``) keep their embedded commas. Falls back to the
    whole DN when no attribute value can be extracted.
    """
    if not dn:
        return ""
    text = dn.strip()
    if "=" not in text:
        return dn
    _, _, value = text.partition("=")
    value = value.lstrip()
    if value.startswith('"'):
        end = value.find('"', 1)
        if end > 0:
            return value[1:end]
    return value.split(",", 1)[0].strip() or dn


def _entry_account_value(entry: Any, account_attr: str) -> str | None:
    """Resolve the account identifier, trying configured attr then well-known fallbacks."""
    candidates = [account_attr, *DEFAULT_ACCOUNT_ATTRS]
    seen: set[str] = set()
    for candidate in candidates:
        key = candidate.lower()
        if key in seen:
            continue
        seen.add(key)
        value = _first(entry.entry_attributes_as_dict.get(candidate))
        if value is None:
            # case-insensitive lookup for directories that lowercase attribute names
            for name, raw in entry.entry_attributes_as_dict.items():
                if name.lower() == key:
                    value = _first(raw)
                    break
        if value:
            return value
    return None


def _build_record(entry: Any, config: LDAPConfig) -> MappedRecord | None:
    """Map an LDAP entry to a MappedRecord; None when the entry has no account id."""
    attributes = entry.entry_attributes_as_dict
    account_value = _entry_account_value(entry, config.account_attr)
    if not account_value:
        return None
    record = MappedRecord(native_id=account_value)
    record.account_name = account_value
    for field_name, attribute in ATTRIBUTE_MAP:
        value = _first(attributes.get(attribute))
        if value is not None:
            setattr(record, field_name, value)
    if not record.display_name:
        record.display_name = _first(attributes.get("cn")) or account_value
    if record.display_name == account_value:
        parts = [
            value
            for value in (
                _first(attributes.get("givenName")),
                _first(attributes.get("sn")),
            )
            if value
        ]
        if parts:
            record.display_name = " ".join(parts)
    passthrough: dict[str, Any] = {}
    for name in PASSTHROUGH_ATTRS:
        if name in attributes:
            passthrough[name] = attributes[name]
    record.attributes = passthrough
    # Canonical keys mirror the mapped fields so identity profile mappings can use them.
    for key in ("display_name", "first_name", "last_name", "email", "department", "title"):
        value = getattr(record, key, None)
        if value is not None:
            record.attributes[key] = value
    groups = _as_list(attributes.get(config.entitlements_attr))
    record.entitlements = [dn_to_cn(group) for group in groups if group]
    return record


def _fetch_accounts_sync(
    config: LDAPConfig, password: str | None
) -> tuple[list[MappedRecord], int, int, int]:
    """Blocking paged account search. Returns (records, skipped, bind_skipped, pages)."""
    settings = get_settings()
    connection = open_connection(config, password)
    records: list[MappedRecord] = []
    skipped = 0
    bind_skipped = 0
    pages = 0
    cookie: str | None = None
    try:
        bind_connection(connection)
        while True:
            pages += 1
            connection.search(
                search_base=config.base_dn,
                search_filter=config.effective_filter(),
                search_scope=_scope_value(config.scope),
                attributes=["*", config.entitlements_attr],
                paged_size=config.page_size or None,
                paged_cookie=cookie,
            )
            for entry in connection.entries:
                record = _build_record(entry, config)
                if record is None:
                    skipped += 1
                    continue
                if config.ignore_bind_account and _is_bind_entry(entry, config):
                    bind_skipped += 1
                    continue
                records.append(record)
            cookie = _page_cookie(connection)
            if not cookie:
                break
            if pages >= settings.ldap_max_pages:
                logger.warning("LDAP paged search stopped after %s page(s) (ldap_max_pages)", pages)
                break
    finally:
        _safe_unbind(connection)
    return records, skipped, bind_skipped, pages


def _paged_search_entries(
    connection: ldap3.Connection,
    config: LDAPConfig,
    search_filter: str,
    attributes: list[str],
) -> tuple[list[Any], int]:
    """Run a paged search over the configured base/scope, returning (entries, pages)."""
    settings = get_settings()
    entries: list[Any] = []
    pages = 0
    cookie: str | None = None
    while True:
        pages += 1
        connection.search(
            search_base=config.base_dn,
            search_filter=search_filter,
            search_scope=_scope_value(config.scope),
            attributes=attributes,
            paged_size=config.page_size or None,
            paged_cookie=cookie,
        )
        entries.extend(list(connection.entries))
        cookie = _page_cookie(connection)
        if not cookie:
            break
        if pages >= settings.ldap_max_pages:
            logger.warning("LDAP paged search stopped after %s page(s) (ldap_max_pages)", pages)
            break
    return entries, pages


def _records_from_entries(
    entries: list[Any], config: LDAPConfig
) -> tuple[list[MappedRecord], int, int]:
    """Map search entries to account records (skipping non-accounts and the bind entry)."""
    records: list[MappedRecord] = []
    skipped = 0
    bind_skipped = 0
    for entry in entries:
        record = _build_record(entry, config)
        if record is None:
            skipped += 1
            continue
        if config.ignore_bind_account and _is_bind_entry(entry, config):
            bind_skipped += 1
            continue
        records.append(record)
    return records, skipped, bind_skipped


def _entry_timestamp(entry: Any, attribute: str) -> str | None:
    """Read a single-valued operational timestamp attribute, normalized to a string."""
    return _first(entry.entry_attributes_as_dict.get(attribute))


def _watermark_from_entries(entries: list[Any], attribute: str) -> str | None:
    """Highest value of an attribute across entries (string comparison on the lexicographic
    GeneralizedTime / integer forms works because both are zero-padded)."""
    values = [value for value in (_entry_timestamp(entry, attribute) for entry in entries) if value]
    return max(values) if values else None


def _delta_filter(config: LDAPConfig, attribute: str, watermark: str) -> str:
    """``(&<effective>(<attr>>=<watermark>))`` — only changed/added entries since the mark."""
    return f"(&{config.effective_filter()}({attribute}>={escape_filter_chars(watermark)}))"


def _fetch_delta_sync(
    config: LDAPConfig, password: str | None, watermark: str | None
) -> tuple[list[MappedRecord], int, int, int, str | None, list[str], str]:
    """Generic LDAP delta: modifyTimestamp (or uSNChanged) high-water filter + id-set read.

    Returns ``(records, skipped, bind_skipped, pages, new_watermark, current_ids, mechanism)``.
    A full read of *ids only* is always done so the caller can diff against the previous
    run's accounts and feed the deletion guard; the changed-entry search carries the full
    attributes only for the entries the directory reports changed.
    """
    connection = open_connection(config, password)
    records: list[MappedRecord] = []
    skipped = 0
    bind_skipped = 0
    pages = 0
    current_ids: list[str] = []
    new_watermark: str | None = watermark
    try:
        bind_connection(connection)
        # 1. Cheap full read of just the id + timestamps: the current id set (for removals)
        #    and the new high-water mark.
        id_entries, id_pages = _paged_search_entries(
            connection,
            config,
            config.effective_filter(),
            [config.account_attr, MODIFY_TIMESTAMP_ATTR, USN_CHANGED_ATTR],
        )
        pages += id_pages
        current_ids = [
            value
            for value in (_entry_account_value(entry, config.account_attr) for entry in id_entries)
            if value
        ]
        usn_watermark = _watermark_from_entries(id_entries, USN_CHANGED_ATTR)
        if usn_watermark is not None:
            mechanism = "modify_timestamp_usn"
            timestamp_attr = USN_CHANGED_ATTR
            new_watermark = usn_watermark
        else:
            mechanism = "modify_timestamp"
            timestamp_attr = MODIFY_TIMESTAMP_ATTR
            new_watermark = _watermark_from_entries(id_entries, MODIFY_TIMESTAMP_ATTR)

        # 2. Changed entries only (full attributes), or the whole directory on the first run.
        if watermark is None or new_watermark is None:
            changed_entries, changed_pages = _paged_search_entries(
                connection,
                config,
                config.effective_filter(),
                ["*", config.entitlements_attr],
            )
        else:
            changed_entries, changed_pages = _paged_search_entries(
                connection,
                config,
                _delta_filter(config, timestamp_attr, watermark),
                ["*", config.entitlements_attr, MODIFY_TIMESTAMP_ATTR, USN_CHANGED_ATTR],
            )
        pages += changed_pages
        records, skipped, bind_skipped = _records_from_entries(changed_entries, config)
    finally:
        _safe_unbind(connection)
    return records, skipped, bind_skipped, pages, new_watermark, current_ids, mechanism


def _rootdse_supports_dirsync(connection: ldap3.Connection) -> bool:
    """True when the directory advertises the AD DirSync control in its rootDSE."""
    try:
        connection.search(
            search_base="",
            search_filter="(objectClass=*)",
            search_scope=ldap3.BASE,
            attributes=["supportedControl"],
        )
    except LDAPException:  # pragma: no cover - defensive; a missing rootDSE means "no"
        return False
    if not connection.entries:
        return False
    values = connection.entries[0].entry_attributes_as_dict.get("supportedControl") or []
    return DIRSYNC_CONTROL_OID in _as_list(values)


def _dirsync_cookie(connection: ldap3.Connection) -> str | None:
    """Read the DirSync response control cookie from the last search, if any."""
    controls = getattr(connection.result, "controls", None) or {}
    control = controls.get(DIRSYNC_CONTROL_OID)
    if not control:
        return None
    value = control.get("value") if isinstance(control, dict) else getattr(control, "value", None)
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="ignore") or None
    return value or None


def _fetch_dirsync_sync(
    config: LDAPConfig, password: str | None, cookie: str | None
) -> tuple[list[MappedRecord], list[str], int, int, str | None]:
    """Active Directory DirSync read: only changed objects since the cookie.

    Returns ``(records, removed_ids, skipped, bind_skipped, new_cookie)``. Deleted objects
    arrive with ``isDeleted=TRUE`` and are returned as removed ids (never hard-deleted).
    """
    connection = open_connection(config, password)
    records: list[MappedRecord] = []
    removed_ids: list[str] = []
    skipped = 0
    bind_skipped = 0
    new_cookie: str | None = cookie
    try:
        bind_connection(connection)
        controls = [DIRSYNC_CONTROL_OID]
        connection.search(
            search_base=config.base_dn,
            search_filter=config.effective_filter(),
            search_scope=_scope_value(config.scope),
            attributes=["*", config.entitlements_attr, "isDeleted"],
            paged_size=config.page_size or None,
            controls=controls,
        )
        for entry in connection.entries:
            attributes = entry.entry_attributes_as_dict
            if _first(attributes.get("isDeleted")) == "TRUE":
                removed_id = _entry_account_value(entry, config.account_attr)
                if removed_id:
                    removed_ids.append(removed_id)
                continue
            record = _build_record(entry, config)
            if record is None:
                skipped += 1
                continue
            if config.ignore_bind_account and _is_bind_entry(entry, config):
                bind_skipped += 1
                continue
            records.append(record)
        new_cookie = _dirsync_cookie(connection) or cookie
    finally:
        _safe_unbind(connection)
    return records, removed_ids, skipped, bind_skipped, new_cookie


def _page_cookie(connection: ldap3.Connection) -> str | None:
    """Read the paged-results cookie from the last search, if any."""
    controls = getattr(connection.result, "controls", None) or {}
    paged = controls.get("1.2.840.113556.1.4.319")
    if not paged and controls:
        # some servers return the control under a different key
        paged = next((value for value in controls.values() if value), None)
    if not paged:
        return None
    value = paged.get("value") if isinstance(paged, dict) else getattr(paged, "value", None)
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="ignore") or None
    return value or None


def _safe_unbind(connection: ldap3.Connection) -> None:
    """Unbind without raising (best-effort cleanup)."""
    try:
        connection.unbind()
    except Exception:  # pragma: no cover - unbind is best effort
        logger.debug("LDAP unbind failed", exc_info=True)


def _is_bind_entry(entry: Any, config: LDAPConfig) -> bool:
    """True when the entry is the service account itself (by DN or account name)."""
    dn = str(getattr(entry, "entry_dn", "") or "")
    if dn and config.bind_dn and dn.strip().lower() == config.bind_dn.strip().lower():
        return True
    bind_cn = dn_to_cn(config.bind_dn)
    if bind_cn:
        attributes = entry.entry_attributes_as_dict
        for candidate in (config.account_attr, "uid", "cn", "sAMAccountName"):
            value = _first(attributes.get(candidate))
            if value and value.strip().lower() == bind_cn.lower():
                return True
    return False


def _fetch_groups_sync(config: LDAPConfig, password: str | None) -> list[dict[str, Any]]:
    """Blocking group search used to complete the entitlement catalog."""
    if not config.group_base_dn:
        return []
    connection = open_connection(config, password)
    groups: list[dict[str, Any]] = []
    cookie: str | None = None
    try:
        bind_connection(connection)
        while True:
            connection.search(
                search_base=config.group_base_dn,
                search_filter=config.group_filter or "(objectClass=group)",
                search_scope=ldap3.SUBTREE,
                attributes=["*", config.group_member_attr],
                paged_size=config.page_size or None,
                paged_cookie=cookie,
            )
            for entry in connection.entries:
                attributes = entry.entry_attributes_as_dict
                name = _first(attributes.get("cn")) or dn_to_cn(entry.entry_dn)
                if not name:
                    continue
                members = _as_list(attributes.get(config.group_member_attr)) or _as_list(
                    attributes.get("uniqueMember")
                )
                groups.append(
                    {
                        "name": name,
                        "display_name": _first(attributes.get("displayName")) or name,
                        "description": _first(attributes.get("description")),
                        "dn": entry.entry_dn,
                        "member_count": len(members),
                    }
                )
            cookie = _page_cookie(connection)
            if not cookie:
                break
    finally:
        _safe_unbind(connection)
    return groups


async def validate(config: dict[str, Any], secret: str | None) -> dict[str, Any]:
    """Connect, bind with the service account and run a one-entry probe search."""
    parsed = LDAPConfig.model_validate(config)
    try:
        return await asyncio.to_thread(_validate_sync, parsed, secret)
    except LDAPConnectorError:
        raise
    except LDAPException as exc:
        raise _map_exception(exc) from exc
    except (OSError, ValueError) as exc:
        raise LDAPConnectorError(f"Could not reach the LDAP server: {exc}") from exc


def _validate_sync(config: LDAPConfig, secret: str | None) -> dict[str, Any]:
    settings = get_settings()
    connection = open_connection(config, secret)
    try:
        bind_connection(connection)
        connection.search(
            search_base=config.base_dn,
            search_filter=config.effective_filter(),
            search_scope=_scope_value(config.scope),
            attributes=[config.account_attr],
            size_limit=1,
        )
        count = len(connection.entries)
        return {
            "ok": True,
            "message": "Bind successful; search returned a result"
            if count
            else "Bind successful; no entries matched the filter",
            "bind_dn": config.bind_dn,
            "base_dn": config.base_dn,
            "sample_count": count,
            "host": config.resolved_host(),
            "port": config.resolved_port(),
            "tls": config.resolved_tls(),
            "encryption": config.encryption_mode,
            "tls_verify": config.tls_verify,
            "warnings": config.warnings(),
            "timeout_seconds": settings.ldap_timeout_seconds,
        }
    finally:
        _safe_unbind(connection)


def _map_exception(exc: Exception) -> LDAPConnectorError:
    """Translate ldap3/socket exceptions into clear, non-leaking messages."""
    name = exc.__class__.__name__
    text = str(exc)
    if isinstance(exc, ldap3.core.exceptions.LDAPBindError):
        return LDAPConnectorError("Service account bind failed: invalid credentials")
    if isinstance(exc, ldap3.core.exceptions.LDAPInvalidDnError):
        return LDAPConnectorError(f"Invalid distinguished name: {text}")
    if "unreachable" in text.lower() or "getaddrinfo" in text.lower() or isinstance(exc, OSError):
        return LDAPConnectorError(f"LDAP server unreachable: {text}")
    return LDAPConnectorError(f"LDAP error ({name}): {text}")


async def fetch(
    config: dict[str, Any], secret: str | None, *, delta: dict[str, Any] | None = None
) -> LDAPSnapshot:
    """Fetch a directory snapshot (paged), outside any DB transaction.

    With ``delta`` (and the config's ``delta_enabled``) the connector fetches only the
    entries changed since the stored watermark / DirSync cookie; otherwise it is a full
    read. Entitlements are always read in full — groups are usually few and the delta
    contract for generic LDAP only covers the account filter.
    """
    parsed = LDAPConfig.model_validate(config)
    try:
        if parsed.delta_enabled and delta is not None:
            return await _fetch_delta(parsed, secret, delta)
        records, skipped, bind_skipped, pages = await asyncio.to_thread(
            _fetch_accounts_sync, parsed, secret
        )
        groups = await asyncio.to_thread(_fetch_groups_sync, parsed, secret)
    except LDAPConnectorError:
        raise
    except LDAPException as exc:
        raise _map_exception(exc) from exc
    except (OSError, ValueError) as exc:
        raise LDAPConnectorError(f"Could not read from the LDAP server: {exc}") from exc
    snapshot = LDAPSnapshot(
        accounts=records,
        entitlements=groups,
        entries_skipped=skipped,
        bind_account_skipped=bind_skipped,
        pages=pages,
    )
    return snapshot


async def _fetch_delta(
    parsed: LDAPConfig, secret: str | None, delta: dict[str, Any]
) -> LDAPSnapshot:
    """Delta fetch: DirSync when advertised, otherwise the modifyTimestamp high-water filter."""
    watermark = str(delta.get("watermark") or "") or None
    cookie = str(delta.get("cookie") or "") or None
    try:
        groups = await asyncio.to_thread(_fetch_groups_sync, parsed, secret)
        # Probe rootDSE once; if DirSync is advertised (AD), use it.
        dirsync = await asyncio.to_thread(_supports_dirsync, parsed, secret)
        if dirsync:
            records, removed_ids, skipped, bind_skipped, new_cookie = await asyncio.to_thread(
                _fetch_dirsync_sync, parsed, secret, cookie
            )
            pages = 1
            snapshot = LDAPSnapshot(
                accounts=records,
                entitlements=groups,
                entries_skipped=skipped,
                bind_account_skipped=bind_skipped,
                pages=pages,
            )
            snapshot.delta = {
                "used_delta": cookie is not None,
                "full": cookie is None,
                "records_fetched": len(records) + len(removed_ids),
                "removed_ids": removed_ids,
                "current_ids": None,
                "users_delta_link": None,
                "groups_delta_link": None,
                "cookie": new_cookie,
                "watermark": None,
                "mechanism": "dirsync",
            }
            return snapshot
        (
            records,
            skipped,
            bind_skipped,
            pages,
            new_watermark,
            current_ids,
            mechanism,
        ) = await asyncio.to_thread(_fetch_delta_sync, parsed, secret, watermark)
    except LDAPConnectorError:
        raise
    except LDAPException as exc:
        raise _map_exception(exc) from exc
    except (OSError, ValueError) as exc:
        raise LDAPConnectorError(f"Could not read from the LDAP server: {exc}") from exc
    snapshot = LDAPSnapshot(
        accounts=records,
        entitlements=groups,
        entries_skipped=skipped,
        bind_account_skipped=bind_skipped,
        pages=pages,
    )
    snapshot.delta = {
        "used_delta": watermark is not None and new_watermark is not None,
        "full": watermark is None,
        "records_fetched": len(records),
        "removed_ids": [],
        "current_ids": current_ids,
        "users_delta_link": None,
        "groups_delta_link": None,
        "cookie": None,
        "watermark": new_watermark,
        "mechanism": mechanism,
    }
    return snapshot


def _supports_dirsync(config: LDAPConfig, password: str | None) -> bool:
    """Blocking rootDSE probe for the AD DirSync control."""
    connection = open_connection(config, password)
    try:
        bind_connection(connection)
        return _rootdse_supports_dirsync(connection)
    finally:
        _safe_unbind(connection)


__all__ = [
    "LDAPConfig",
    "LDAPConnectorError",
    "LDAPSnapshot",
    "dn_to_cn",
    "escape_filter_chars",
    "fetch",
    "validate",
]
