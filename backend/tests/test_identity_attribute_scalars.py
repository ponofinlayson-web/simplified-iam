"""Multi-valued source attributes must land in identity columns as one clean scalar.

A directory (ldap3) returns every attribute as a list; the LDAP connector keeps the raw
values in ``record.attributes``. Before 0.8.1 a profile that mapped ``email ← mail`` stored
``"['jdoe@corp.example.com']"`` on the identity. These tests fail on that code.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import select

from app.models.account import Account
from app.models.identity import Identity
from app.models.identity_profile import IdentityProfile
from app.models.source import DataSource
from app.services.aggregation import apply_snapshot
from app.services.connectors.delimited_file import MappedRecord
from app.services.correlation import account_attr_value
from app.services.identity_attributes import AccountRecord, apply_transform, mapped_value, scalar
from app.services.precedence import recompute_identities, repair_scalar_columns

LDAP_MAPPING = [
    {"identity_attr": "username", "source_attr": "uid", "transform": "none"},
    {"identity_attr": "email", "source_attr": "mail", "transform": "lower"},
    {"identity_attr": "display_name", "source_attr": "cn", "transform": "none"},
    {"identity_attr": "department", "source_attr": "departmentNumber", "transform": "none"},
    {"identity_attr": "manager", "source_attr": "manager", "transform": "none"},
]


def _ldap_record(
    uid: str, mail: str, cn: str, department: str, manager: str | None
) -> MappedRecord:
    """A record shaped exactly like ``ldap_directory._build_record`` produces one."""
    # Like the LDAP connector: typed fields from ATTRIBUTE_MAP, ``manager`` only in attributes.
    record = MappedRecord(native_id=uid, account_name=uid, display_name=cn, email=mail)
    raw = {
        "uid": [uid],
        "cn": [cn],
        "mail": [mail],
        "departmentNumber": [department],
        "department": [department],
        "manager": [f"uid={manager},ou=people,dc=corp" if manager else ""],
        "givenName": ["Jane"],
    }
    # Canonical keys mirror the mapped fields so profile mappings can use them (scalars).
    mirrored = {"display_name": cn, "email": mail, "first_name": "Jane", "department": department}
    record.attributes = {**raw, **mirrored}
    return record


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (["jdoe@corp.example.com"], "jdoe@corp.example.com"),
        (["", " ", "jdoe@corp.example.com"], "jdoe@corp.example.com"),
        ([], None),
        (None, None),
        (b"jdoe@corp.example.com", "jdoe@corp.example.com"),
        ("  jdoe@corp.example.com  ", "jdoe@corp.example.com"),
        ("jdoe@corp.example.com", "jdoe@corp.example.com"),
        (("",), None),
    ],
)
def test_scalar_normalises_lists_bytes_and_strings(raw: Any, expected: str | None) -> None:
    assert scalar(raw) == expected


def test_mapped_value_never_returns_a_list_repr() -> None:
    record = _ldap_record("jdoe", "JDoe@Corp.example.com", "Jane Doe", "Sales", "asmith")
    assert mapped_value(record, {"source_attr": "mail", "transform": "lower"}) == (
        "jdoe@corp.example.com"
    )
    assert apply_transform(["Sales"], "none") == "Sales"
    assert "'[" not in (apply_transform(record.attributes["mail"], "none") or "")


@pytest.mark.asyncio
async def test_sync_and_recompute_yield_clean_scalars_for_a_directory(db) -> None:  # noqa: ANN001
    source = DataSource(
        name="corp-directory",
        source_type="ldap",
        is_authoritative=True,
        connector_config={},
        correlation_config=[{"account_attr": "mail", "identity_attr": "email"}],
    )
    db.add(source)
    await db.flush()
    db.add(
        IdentityProfile(
            name="Directory profile",
            source_id=source.id,
            auth_mode="local",
            attribute_mappings=LDAP_MAPPING,
        )
    )
    records = [
        _ldap_record("asmith", "asmith@corp.example.com", "Alice Smith", "Engineering", None),
        _ldap_record("jdoe", "jdoe@corp.example.com", "Jane Doe", "Sales", "asmith"),
    ]
    await apply_snapshot(db, source, records)
    await db.commit()

    identities = {row.username: row for row in (await db.execute(select(Identity))).scalars().all()}
    assert set(identities) == {"asmith", "jdoe"}
    jane = identities["jdoe"]
    assert jane.email == "jdoe@corp.example.com"
    assert jane.display_name == "Jane Doe"
    assert jane.department == "Sales"
    assert jane.manager_identity_id == identities["asmith"].id
    assert jane.attribute_source_id == source.id

    # The stored account keeps the directory's lists (the raw evidence); the identity does not.
    account = await db.scalar(select(Account).where(Account.native_id == "jdoe"))
    assert account.attributes["mail"] == ["jdoe@corp.example.com"]
    assert AccountRecord.from_account(account).email == "jdoe@corp.example.com"

    # A recompute from the stored accounts (no connector) sees the same clean values.
    jane.email = "stale@example.com"
    jane.department = "['Sales']"
    jane.manager_identity_id = None
    await db.commit()
    result = await recompute_identities(db, [jane.id])
    await db.commit()
    await db.refresh(jane)
    assert result.value_changes == 2
    assert result.manager_changed == 1
    assert jane.email == "jdoe@corp.example.com"
    assert jane.department == "Sales"
    assert jane.manager_identity_id == identities["asmith"].id


@pytest.mark.asyncio
async def test_boot_repair_fixes_rows_written_by_the_old_code(db) -> None:  # noqa: ANN001
    """An upgrade repairs pre-0.8.1 rows on boot, with no re-sync."""
    source = DataSource(
        name="corp-directory",
        source_type="ldap",
        is_authoritative=True,
        connector_config={},
        correlation_config=[],
    )
    db.add(source)
    await db.flush()
    db.add(
        IdentityProfile(
            name="Directory profile",
            source_id=source.id,
            auth_mode="local",
            attribute_mappings=LDAP_MAPPING,
        )
    )
    record = _ldap_record("jdoe", "jdoe@corp.example.com", "Jane Doe", "Sales", None)
    await apply_snapshot(db, source, [record])
    # Simulate the old code's output on the identity row.
    jane = await db.scalar(select(Identity).where(Identity.username == "jdoe"))
    jane.email = "['jdoe@corp.example.com']"
    jane.department = "['Sales']"
    await db.commit()

    assert await repair_scalar_columns(db) == 2
    await db.refresh(jane)
    assert jane.email == "jdoe@corp.example.com"
    assert jane.department == "Sales"
    # Idempotent: nothing left to repair.
    assert await repair_scalar_columns(db) == 0


@pytest.mark.asyncio
async def test_boot_repair_unwraps_a_row_no_source_can_explain(db) -> None:  # noqa: ANN001
    """With no account to recompute from, the value inside the repr is recovered, not lost."""
    db.add(
        Identity(
            username="ghost",
            email="['ghost@corp.example.com']",
            department="['Sales', 'EMEA']",
            display_name=None,
            is_active=True,
            lifecycle_state="active",
        )
    )
    await db.commit()
    assert await repair_scalar_columns(db) == 2
    ghost = await db.scalar(select(Identity).where(Identity.username == "ghost"))
    assert ghost.email == "ghost@corp.example.com"
    assert ghost.department == "Sales"
    assert await repair_scalar_columns(db) == 0


@pytest.mark.asyncio
async def test_correlation_key_uses_the_clean_scalar(db) -> None:  # noqa: ANN001
    source = DataSource(name="app", source_type="web_api", connector_config={})
    db.add(source)
    await db.flush()
    identity = Identity(username="jdoe", email="jdoe@corp.example.com", is_active=True)
    db.add(identity)
    account = Account(
        source_id=source.id,
        native_id="500",
        attributes={"mail": ["JDoe@Corp.example.com"]},
    )
    db.add(account)
    await db.commit()
    assert account_attr_value(account, "mail") == "JDoe@Corp.example.com"
    assert account_attr_value(account, "MAIL") == "JDoe@Corp.example.com"
    assert account_attr_value(account, "missing") is None


@pytest.mark.asyncio
async def test_first_and_last_name_pass_through_sync_and_recompute(db) -> None:  # noqa: ANN001
    """A directory profile mapping ``first_name <- givenName`` / ``last_name <- sn`` lands."""
    source = DataSource(
        name="corp-directory",
        source_type="ldap",
        is_authoritative=True,
        connector_config={},
        correlation_config=[],
    )
    db.add(source)
    await db.flush()
    mapping = [
        *LDAP_MAPPING,
        {"identity_attr": "first_name", "source_attr": "givenName", "transform": "none"},
        {"identity_attr": "last_name", "source_attr": "sn", "transform": "none"},
    ]
    db.add(
        IdentityProfile(
            name="Directory profile",
            source_id=source.id,
            auth_mode="local",
            attribute_mappings=mapping,
        )
    )
    record = _ldap_record("jdoe", "jdoe@corp.example.com", "Jane Doe", "Sales", None)
    record.attributes["sn"] = ["Doe"]
    await apply_snapshot(db, source, [record])
    await db.commit()
    jane = await db.scalar(select(Identity).where(Identity.username == "jdoe"))
    assert jane.first_name == "Jane"
    assert jane.last_name == "Doe"
    # Recompute from the stored account sees the same values.
    jane.first_name = None
    await db.commit()
    result = await recompute_identities(db, [jane.id])
    await db.commit()
    await db.refresh(jane)
    assert result.value_changes == 1
    assert jane.first_name == "Jane"
    assert jane.last_name == "Doe"


@pytest.mark.asyncio
async def test_boot_repair_leaves_a_legitimate_bracket_value_alone(db) -> None:  # noqa: ANN001
    """A value that merely contains ``['`` is not a list repr and must survive the repair."""
    db.add(Identity(username="odd", email="o['brien@corp.example.com", is_active=True))
    await db.commit()
    assert await repair_scalar_columns(db) == 0
    odd = await db.scalar(select(Identity).where(Identity.username == "odd"))
    assert odd.email == "o['brien@corp.example.com"
