"""Pure SCIM record mapping (no I/O): users to account records, groups to catalog entries."""

from __future__ import annotations

from typing import Any

from app.schemas.source import SCIM_ENTERPRISE_SCHEMA
from app.services.connectors import http_common
from app.services.connectors.delimited_file import MappedRecord

GROUP_TYPE = "group"

_text = http_common.text


def work_email(user: dict[str, Any]) -> str | None:
    """``emails[type eq "work"].value``; falls back to the primary address, then any."""
    emails = [item for item in user.get("emails") or [] if isinstance(item, dict)]
    for item in emails:
        if (_text(item.get("type")) or "").lower() == "work":
            value = _text(item.get("value"))
            if value:
                return value
    for item in emails:
        if item.get("primary") is True:
            value = _text(item.get("value"))
            if value:
                return value
    for item in emails:
        value = _text(item.get("value"))
        if value:
            return value
    return None


def group_ref_name(entry: dict[str, Any]) -> str | None:
    """A group reference's name: ``display``, else the last path segment of ``$ref``."""
    display = _text(entry.get("display"))
    if display:
        return display
    ref = _text(entry.get("$ref")) or _text(entry.get("value"))
    return (ref.rstrip("/").rsplit("/", 1)[-1] or None) if ref else None


def _locality(user: dict[str, Any]) -> str | None:
    addresses = user.get("addresses")
    if isinstance(addresses, list) and addresses and isinstance(addresses[0], dict):
        return _text(addresses[0].get("locality"))
    return None


def build_user_record(user: dict[str, Any]) -> tuple[MappedRecord | None, bool]:
    """Map one SCIM user to an account record. Returns ``(record, is_inactive)``.

    Core attributes: ``id`` -> native id, ``userName`` -> account name, ``name.formatted`` /
    ``displayName`` -> display name, work email -> email, ``active`` -> ``is_active``. The
    enterprise extension (``department``, ``manager.value``, ``employeeNumber``, ``division``)
    and ``meta.created`` / ``meta.lastModified`` are kept in the attributes JSON for identity
    profiles and later phases.
    """
    native_id = _text(user.get("id"))
    if not native_id:
        return None, False
    name = user.get("name") if isinstance(user.get("name"), dict) else {}
    display = _text(name.get("formatted")) or _text(user.get("displayName"))
    user_name = _text(user.get("userName"))
    email = work_email(user)
    enterprise = user.get(SCIM_ENTERPRISE_SCHEMA)
    enterprise = enterprise if isinstance(enterprise, dict) else {}
    manager = enterprise.get("manager") if isinstance(enterprise.get("manager"), dict) else {}
    meta = user.get("meta") if isinstance(user.get("meta"), dict) else {}
    active = user.get("active")
    is_active = True if active is None else bool(active)
    record = MappedRecord(
        native_id=native_id,
        account_name=user_name or email or native_id,
        display_name=display or user_name or native_id,
        email=email,
        manager=_text(manager.get("value")) or _text(manager.get("displayName")),
        department=_text(enterprise.get("department")),
        title=_text(user.get("title")),
        location=_locality(user),
        first_name=_text(name.get("givenName")),
        last_name=_text(name.get("familyName")),
    )
    attributes: dict[str, Any] = {
        key: value
        for key, value in user.items()
        if value is None or isinstance(value, (str, int, float, bool))
    }
    attributes.update(
        {
            "is_active": is_active,
            "userName": user_name,
            "displayName": record.display_name,
            "externalId": _text(user.get("externalId")),
            "department": record.department,
            "title": record.title,
            "employeeNumber": _text(enterprise.get("employeeNumber")),
            "division": _text(enterprise.get("division")),
            "manager": record.manager,
            "meta_created": _text(meta.get("created")),
            "meta_last_modified": _text(meta.get("lastModified")),
        }
    )
    record.attributes = {key: value for key, value in attributes.items() if value not in (None, "")}
    return record, not is_active


def group_name(group: dict[str, Any]) -> str | None:
    """A group's display name, falling back to its id."""
    return _text(group.get("displayName")) or _text(group.get("id"))


def group_entitlement(
    group: dict[str, Any], prefix: str, member_count: int
) -> dict[str, Any] | None:
    """One catalog entry per SCIM group; never privileged (manual override / catalog link only)."""
    display = group_name(group)
    if not display:
        return None
    return {
        "name": f"{prefix}{display}",
        "display_name": display,
        "description": _text(group.get("description")),
        "entitlement_type": GROUP_TYPE,
        "is_privileged": False,
        "attributes": {"group_id": _text(group.get("id")), "member_count": member_count},
    }


def dicts(value: Any) -> list[dict[str, Any]]:
    return [item for item in (value or []) if isinstance(item, dict)]


def membership_from_groups(groups: list[dict[str, Any]]) -> dict[str, list[str]]:
    """``{user id: [group display names]}`` from each group's ``members[]``."""
    membership: dict[str, list[str]] = {}
    for group in groups:
        name = group_name(group) or ""
        for member in dicts(group.get("members")):
            member_id = _text(member.get("value")) or _text(member.get("$ref"))
            if member_id and name:
                membership.setdefault(member_id.rsplit("/", 1)[-1], []).append(name)
    return membership


def public_record(record: MappedRecord) -> dict[str, Any]:
    """The fields of a mapped account shown in a test-connection / preview response."""
    return {
        "native_id": record.native_id,
        "account_name": record.account_name,
        "display_name": record.display_name,
        "email": record.email,
        "department": record.department,
        "entitlements": list(record.entitlements),
        "attributes": dict(record.attributes),
    }


def apply_member_counts(accounts: list[MappedRecord], entitlements: list[dict[str, Any]]) -> None:
    """Fill ``member_count`` on each catalog entry from the assembled accounts."""
    counts: dict[str, int] = {}
    for record in accounts:
        for name in record.entitlements:
            counts[name] = counts.get(name, 0) + 1
    for entry in entitlements:
        entry["attributes"]["member_count"] = counts.get(entry["name"], 0)


__all__ = [
    "GROUP_TYPE",
    "apply_member_counts",
    "build_user_record",
    "dicts",
    "group_entitlement",
    "group_name",
    "group_ref_name",
    "membership_from_groups",
    "public_record",
    "work_email",
]
