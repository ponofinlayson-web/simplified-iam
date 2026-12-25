"""Identity attribute mapping shared by sync and recompute.

``record_attr`` resolves a source attribute from either a parsed ``MappedRecord`` (a live
sync) or a stored ``Account`` (a recompute, which never calls a connector). Both paths must
produce the same value for the same data, so the lookup lives in exactly one place.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.services.connectors.delimited_file import MappedRecord

DIRECT_FIELDS = (
    "native_id",
    "account_name",
    "display_name",
    "first_name",
    "last_name",
    "email",
    "manager",
    "department",
    "title",
    "location",
)


@dataclass
class AccountRecord:
    """An account-backed record: the same shape ``record_attr`` reads from a ``MappedRecord``."""

    native_id: str
    account_name: str | None = None
    display_name: str | None = None
    email: str | None = None
    manager: str | None = None
    department: str | None = None
    title: str | None = None
    location: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    attributes: dict[str, Any] | None = None

    @classmethod
    def from_account(cls, account: Any) -> AccountRecord:
        """Build a record from a stored account row (``attributes`` holds the source columns).

        Every field goes through ``scalar``: a directory account's ``attributes`` JSON keeps
        multi-valued attributes as lists, and a recompute must see the same value a sync did.
        """
        attributes = dict(account.attributes or {})
        return cls(
            native_id=scalar(account.native_id) or "",
            account_name=scalar(account.account_name),
            display_name=scalar(account.display_name),
            email=scalar(account.email),
            manager=scalar(attributes.get("manager")),
            department=scalar(attributes.get("department")),
            title=scalar(attributes.get("title")),
            location=scalar(attributes.get("location")),
            first_name=scalar(attributes.get("first_name")),
            last_name=scalar(attributes.get("last_name")),
            attributes=attributes,
        )


def scalar(value: Any) -> str | None:
    """Normalise a source value to the one scalar an identity column can hold.

    Directories return multi-valued attributes as lists (ldap3: ``["jdoe@corp.example.com"]``)
    and sometimes bytes; a delimited file gives strings. The first non-empty item wins, so an
    identity column never receives ``"['jdoe@corp.example.com']"``.
    """
    if value is None:
        return None
    if isinstance(value, (list, tuple, set)):
        for item in value:
            text = scalar(item)
            if text:
                return text
        return None
    if isinstance(value, (bytes, bytearray)):
        value = bytes(value).decode("utf-8", errors="replace")
    if isinstance(value, (dict, bool)):
        return None
    text = str(value).strip()
    return text or None


def apply_transform(value: Any, transform: str) -> str | None:
    """Apply one of the fixed transform set (``none``, ``lower``, ``upper``, ``trim``)."""
    text = scalar(value)
    if text is None:
        return None
    if transform == "lower":
        return text.lower()
    if transform == "upper":
        return text.upper()
    return text


def record_attr(record: Any, name: str) -> Any:
    """Resolve a source attribute by name from a record or an account-backed record.

    Core columns are read from the typed fields, falling back to the raw ``attributes`` JSON
    when the typed field is empty (a directory profile may map ``manager ← manager`` while
    the connector only stored the raw attribute); anything else comes from ``attributes``,
    tolerating case differences between the profile mapping and the stored keys.
    """
    attributes = getattr(record, "attributes", None) or {}
    if name in DIRECT_FIELDS:
        value = getattr(record, name, None)
        if value not in (None, ""):
            return value
        if name in attributes:
            return attributes[name]
    if name in attributes:
        return attributes[name]
    lowered = name.lower()
    for key, value in attributes.items():
        if key.lower() == lowered:
            return value
    return None


def mapped_value(record: Any, mapping: dict[str, Any]) -> str | None:
    """Resolve one profile mapping (source attribute + transform) as a clean scalar.

    This is the single door into an identity column: the raw value may be a list (directory),
    bytes or a string; ``apply_transform`` normalises it before applying the transform.
    """
    return apply_transform(
        record_attr(record, mapping.get("source_attr", "")),
        mapping.get("transform", "none"),
    )


def identity_key(mappings: list[dict[str, Any]], record: Any) -> str | None:
    """The identity key for a record: the mapped username, else the account name / native id."""
    for mapping in mappings:
        if mapping.get("identity_attr") == "username":
            value = mapped_value(record, mapping)
            if value:
                return value
    return scalar(getattr(record, "account_name", None)) or scalar(
        getattr(record, "native_id", None)
    )


def as_mapped_record(record: MappedRecord) -> MappedRecord:
    """Pass a ``MappedRecord`` through (typed helper for callers that hold either shape)."""
    return record
