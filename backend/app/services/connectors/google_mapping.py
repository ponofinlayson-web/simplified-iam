"""Pure Google Workspace record mapping (no I/O): users to accounts, groups/roles to entries."""

from __future__ import annotations

from typing import Any

from app.services.connectors import http_common
from app.services.connectors.delimited_file import MappedRecord

GROUP_TYPE = "group"
ROLE_TYPE = "role"
SUPER_ADMIN_ROLE_ID = "superadmin"
# Role names treated as privileged by the connector. The built-in super-admin role is matched by
# id and by ``isSuperAdminRole``; anything else is an admin's ``is_privileged`` override.
PRIVILEGED_ROLE_NAMES = frozenset({"_SUPER_ADMIN_ROLE_NAME", "SUPER_ADMIN", "Super Admin"})

_text = http_common.text


def _dicts(value: Any) -> list[dict[str, Any]]:
    return [item for item in (value or []) if isinstance(item, dict)]


def _scalars(data: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in data.items() if isinstance(value, (str, int, float, bool))}


def _custom_schema_fields(user: dict[str, Any]) -> dict[str, Any]:
    """Flatten ``customSchemas.<Schema>.<field>`` into ``customSchemas.<Schema>.<field>`` keys."""
    flattened: dict[str, Any] = {}
    schemas = user.get("customSchemas")
    if not isinstance(schemas, dict):
        return flattened
    for schema_name, fields in schemas.items():
        if not isinstance(fields, dict):
            continue
        for field, value in fields.items():
            if isinstance(value, list):
                value = ", ".join(str(item) for item in value if item is not None)
            if isinstance(value, dict):
                continue
            flattened[f"customSchemas.{schema_name}.{field}"] = value
    return flattened


def _joined_name(name: dict[str, Any]) -> str | None:
    parts = [_text(name.get("givenName")), _text(name.get("familyName"))]
    joined = " ".join(part for part in parts if part)
    return joined or None


def _first_value(entries: Any, key: str) -> str | None:
    """``entries[0][key]`` for a list of objects, else ``None``."""
    if not isinstance(entries, list) or not entries or not isinstance(entries[0], dict):
        return None
    return _text(entries[0].get(key))


def _manager_email(user: dict[str, Any]) -> str | None:
    """The ``relations[]`` entry of type ``manager`` (Directory API ``relations``)."""
    for relation in _dicts(user.get("relations")):
        if str(relation.get("type", "")).lower() == "manager":
            return _text(relation.get("value"))
    return None


def build_user_record(
    user: dict[str, Any], *, include_suspended: bool, include_archived: bool
) -> tuple[MappedRecord | None, dict[str, Any]]:
    """Map one Directory user. Returns ``(record | None, flags)`` with ``suspended``/``archived``/
    ``privileged`` flags; ``None`` when the user is excluded by configuration."""
    native_id = _text(user.get("id"))
    if not native_id:
        return None, {}
    suspended = bool(user.get("suspended"))
    archived = bool(user.get("archived"))
    if suspended and not include_suspended:
        return None, {"suspended": True, "excluded": True}
    if archived and not include_archived:
        return None, {"archived": True, "excluded": True}
    name = user.get("name") if isinstance(user.get("name"), dict) else {}
    full_name = _text(name.get("fullName")) or _joined_name(name)
    email = _text(user.get("primaryEmail"))
    aliases = [item for item in map(_text, user.get("aliases") or []) if item]
    org_unit = _text(user.get("orgUnitPath"))
    is_admin = bool(user.get("isAdmin"))
    is_delegated = bool(user.get("isDelegatedAdmin"))
    record = MappedRecord(
        native_id=native_id,
        account_name=email or native_id,
        display_name=full_name or email or native_id,
        email=email,
        department=_text(user.get("department")),
        title=_text(user.get("title")),
        location=_first_value(user.get("locations"), "area"),
        first_name=_text(name.get("givenName")),
        last_name=_text(name.get("familyName")),
        manager=_manager_email(user),
    )
    attributes: dict[str, Any] = {
        "id": native_id,
        "primaryEmail": email,
        "name_fullName": full_name,
        "aliases": aliases,
        "suspended": suspended,
        "archived": archived,
        "orgUnitPath": org_unit,
        "lastLoginTime": _text(user.get("lastLoginTime")),
        "isAdmin": is_admin,
        "isDelegatedAdmin": is_delegated,
        "creationTime": _text(user.get("creationTime")),
        "lastModifiedTime": _text(user.get("lastModifiedTime")),
        "is_active": not suspended,
        "department": record.department,
        "title": record.title,
        "location": record.location,
        "manager": record.manager,
    }
    attributes.update(_custom_schema_fields(user))
    record.attributes = {key: value for key, value in attributes.items() if value not in (None, "")}
    flags = {
        "suspended": suspended,
        "archived": archived,
        "super_admin": is_admin,
        "delegated_admin": is_delegated,
        "privileged": is_admin or is_delegated,
    }
    return record, flags


def apply_role_privilege(record: MappedRecord, privileged_role: bool) -> bool:
    """Mark an account privileged when one of its assigned roles is privileged."""
    if privileged_role:
        record.attributes["is_privileged"] = True
        return True
    if record.attributes.get("isAdmin") or record.attributes.get("isDelegatedAdmin"):
        record.attributes["is_privileged"] = True
        return True
    return False


def role_is_privileged(role: dict[str, Any]) -> bool:
    """The built-in super-admin role (by id or ``isSuperAdminRole``) and the named list."""
    if bool(role.get("isSuperAdminRole")):
        return True
    role_id = _text(role.get("roleId"))
    return role_id == SUPER_ADMIN_ROLE_ID or _text(role.get("roleName")) in PRIVILEGED_ROLE_NAMES


def role_entitlement(role: dict[str, Any], prefix: str) -> dict[str, Any] | None:
    name = _text(role.get("roleName"))
    if not name:
        return None
    return {
        "name": f"{prefix}role:{name}",
        "display_name": name,
        "description": _text(role.get("roleDescription")),
        "entitlement_type": ROLE_TYPE,
        "is_privileged": role_is_privileged(role),
        "attributes": {
            "role_id": _text(role.get("roleId")),
            "is_super_admin": bool(role.get("isSuperAdminRole")),
        },
    }


def group_entitlement(
    group: dict[str, Any], prefix: str, member_count: int = 0
) -> dict[str, Any] | None:
    email = _text(group.get("email"))
    if not email:
        return None
    return {
        "name": f"{prefix}group:{email}",
        "display_name": _text(group.get("name")) or email,
        "description": _text(group.get("description")),
        "entitlement_type": GROUP_TYPE,
        "is_privileged": False,
        "attributes": {
            "group_id": _text(group.get("id")),
            "email": email,
            "member_count": member_count,
        },
    }


def public_record(record: MappedRecord) -> dict[str, Any]:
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


def attach_roles(
    record: MappedRecord,
    assignments: list[dict[str, Any]],
    role_by_id: dict[str | None, dict[str, Any]],
    prefix: str,
) -> bool:
    """Add ``google:role:<name>`` entitlements; True when one of the roles is privileged."""
    privileged = False
    for assignment in assignments:
        role = role_by_id.get(_text(assignment.get("roleId")))
        name = _text(role.get("roleName")) if role else None
        if not name:
            continue
        qualified = f"{prefix}role:{name}"
        record.entitlements.append(qualified)
        record.entitlement_types[qualified] = ROLE_TYPE
        privileged = privileged or role_is_privileged(role)
    return privileged


__all__ = [
    "GROUP_TYPE",
    "apply_member_counts",
    "PRIVILEGED_ROLE_NAMES",
    "ROLE_TYPE",
    "SUPER_ADMIN_ROLE_ID",
    "apply_role_privilege",
    "attach_roles",
    "build_user_record",
    "group_entitlement",
    "public_record",
    "role_entitlement",
    "role_is_privileged",
]
