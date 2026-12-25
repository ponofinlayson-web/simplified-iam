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
        """Build a record from a stored account row (``attributes`` holds the source columns)."""
        attributes = dict(account.attributes or {})
        return cls(
            native_id=account.native_id,
            account_name=account.account_name,
            display_name=account.display_name,
            email=account.email,
            manager=attributes.get("manager"),
            department=attributes.get("department"),
            title=attributes.get("title"),
            location=attributes.get("location"),
            first_name=attributes.get("first_name"),
            last_name=attributes.get("last_name"),
            attributes=attributes,
        )


def apply_transform(value: Any, transform: str) -> Any:
    """Apply one of the fixed transform set (``none``, ``lower``, ``upper``, ``trim``)."""
    if value is None:
        return None
    text = str(value)
    if transform == "lower":
        return text.lower()
    if transform == "upper":
        return text.upper()
    if transform == "trim":
        return text.strip()
    return text


def record_attr(record: Any, name: str) -> Any:
    """Resolve a source attribute by name from a record or an account-backed record.

    Core columns are read from the typed fields; anything else comes from the ``attributes``
    JSON, tolerating case differences between the profile mapping and the stored keys.
    """
    if name in DIRECT_FIELDS:
        return getattr(record, name, None)
    attributes = getattr(record, "attributes", None) or {}
    if name in attributes:
        return attributes[name]
    lowered = name.lower()
    for key, value in attributes.items():
        if key.lower() == lowered:
            return value
    return None


def mapped_value(record: Any, mapping: dict[str, Any]) -> Any:
    """Resolve one profile mapping (source attribute + transform) from a record."""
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
                return str(value)
    return getattr(record, "account_name", None) or getattr(record, "native_id", None)


def as_mapped_record(record: MappedRecord) -> MappedRecord:
    """Pass a ``MappedRecord`` through (typed helper for callers that hold either shape)."""
    return record
