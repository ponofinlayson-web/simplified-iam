"""Aggregation semantics: table-driven tests for upsert, guard, junctions, identities."""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account, AccountEntitlement
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.models.identity_profile import IdentityProfile
from app.models.source import DataSource
from app.services.aggregation import AggregationError, apply_snapshot, check_delete_guard
from app.services.connectors.delimited_file import MappedRecord


def make_source(**overrides) -> DataSource:
    defaults = {
        "name": "Employees",
        "source_type": "delimited_file",
        "is_authoritative": True,
        "delete_guard_percent": 10,
        "connector_config": {},
    }
    defaults.update(overrides)
    return DataSource(**defaults)


async def add_profile(db: AsyncSession, source: DataSource) -> IdentityProfile:
    profile = IdentityProfile(
        name="Employees profile",
        source_id=source.id,
        priority=10,
        attribute_mappings=[
            {"identity_attr": "username", "source_attr": "email", "transform": "lower"},
            {"identity_attr": "email", "source_attr": "email", "transform": "lower"},
            {"identity_attr": "display_name", "source_attr": "name", "transform": "none"},
            {"identity_attr": "department", "source_attr": "department", "transform": "none"},
            {"identity_attr": "first_name", "source_attr": "first_name", "transform": "none"},
            {"identity_attr": "last_name", "source_attr": "last_name", "transform": "none"},
        ],
    )
    db.add(profile)
    await db.flush()
    return profile


def record(
    native_id: str,
    name: str | None = None,
    email: str | None = None,
    department: str | None = None,
    entitlements: list[str] | None = None,
    manager: str | None = None,
) -> MappedRecord:
    return MappedRecord(
        native_id=native_id,
        account_name=name or native_id,
        display_name=name,
        email=email,
        department=department,
        manager=manager,
        entitlements=entitlements or [],
        # Real parsed records carry every source column in attributes.
        attributes={
            key: value
            for key, value in {
                "id": native_id,
                "name": name,
                "email": email,
                "manager": manager,
                "department": department,
            }.items()
            if value is not None
        },
    )


@pytest.mark.parametrize(
    ("existing", "missing", "guard", "raises"),
    [
        (100, 10, 10, False),  # exactly at threshold is allowed
        (100, 11, 10, True),  # one over trips the guard
        (10, 0, 10, False),  # nothing missing
        (0, 5, 10, False),  # no baseline: nothing to protect
        (50, 5, 10, False),  # 10% boundary
        (50, 6, 10, True),  # 12% trips
    ],
)
def test_check_delete_guard_table(existing, missing, guard, raises):
    if raises:
        with pytest.raises(AggregationError):
            check_delete_guard(existing, missing, guard)
    else:
        check_delete_guard(existing, missing, guard)


async def test_apply_snapshot_creates_accounts_and_entitlements(db: AsyncSession):
    source = make_source()
    db.add(source)
    await db.flush()
    await add_profile(db, source)

    result = await apply_snapshot(
        db,
        source,
        [
            record("1", "Alice", "alice@example.com", "Engineering", ["admins", "devs"]),
            record("2", "Bob", "bob@example.com", "Engineering", ["devs"]),
        ],
    )
    await db.commit()

    accounts = (await db.execute(select(Account))).scalars().all()
    entitlements = (await db.execute(select(Entitlement))).scalars().all()
    assert len(accounts) == 2
    assert len(entitlements) == 2
    assert result.accounts_created == 2
    assert result.entitlements_created == 2
    assert {e.name for e in entitlements} == {"admins", "devs"}

    alice = next(a for a in accounts if a.native_id == "1")
    assert {e.name for e in alice.entitlements} == {"admins", "devs"}


async def test_apply_snapshot_is_idempotent_upsert(db: AsyncSession):
    source = make_source()
    db.add(source)
    await db.flush()
    await apply_snapshot(
        db, source, [record("1", "Alice", "alice@example.com", entitlements=["devs"])]
    )
    first = await apply_snapshot(
        db, source, [record("1", "Alice", "alice@example.com", entitlements=["devs"])]
    )
    accounts = (await db.execute(select(Account))).scalars().all()
    entitlements = (await db.execute(select(Entitlement))).scalars().all()
    assert len(accounts) == 1
    assert len(entitlements) == 1
    assert first.accounts_created == 0
    assert first.accounts_updated == 1


async def test_apply_snapshot_replaces_junction_per_account(db: AsyncSession):
    source = make_source()
    db.add(source)
    await db.flush()
    await apply_snapshot(
        db, source, [record("1", "Alice", "a@example.com", entitlements=["devs", "admins"])]
    )
    await apply_snapshot(db, source, [record("1", "Alice", "a@example.com", entitlements=["devs"])])
    alice = (await db.execute(select(Account))).scalar_one()
    assert [e.name for e in alice.entitlements] == ["devs"]
    junction = (await db.execute(select(AccountEntitlement))).scalars().all()
    assert len(junction) == 1


async def test_apply_snapshot_dedupes_duplicate_entitlement_names(db: AsyncSession):
    """A connector may emit the same entitlement name twice (group + role displayName clash);
    the UNIQUE(account_id, entitlement_id) junction must not blow up."""
    source = make_source()
    db.add(source)
    await db.flush()
    await apply_snapshot(
        db,
        source,
        [record("1", "Alice", "a@example.com", entitlements=["devs", "devs", "admins", "devs"])],
    )
    alice = (await db.execute(select(Account))).scalar_one()
    assert sorted(e.name for e in alice.entitlements) == ["admins", "devs"]
    junction = (await db.execute(select(AccountEntitlement))).scalars().all()
    assert len(junction) == 2


async def test_apply_snapshot_flags_missing_accounts_inactive(db: AsyncSession):
    source = make_source()
    db.add(source)
    await db.flush()
    await add_profile(db, source)
    await apply_snapshot(
        db,
        source,
        [record(str(i), f"User{i}", f"u{i}@example.com") for i in range(1, 21)],
    )
    # Remove 2 of 20 (10% -> allowed)
    await apply_snapshot(
        db,
        source,
        [record(str(i), f"User{i}", f"u{i}@example.com") for i in range(1, 19)],
    )
    accounts = (await db.execute(select(Account))).scalars().all()
    inactive = [a for a in accounts if not a.is_active]
    assert len(inactive) == 2
    assert {a.native_id for a in inactive} == {"19", "20"}


async def test_apply_snapshot_guard_aborts_before_writes(db: AsyncSession):
    source = make_source()
    db.add(source)
    await db.flush()
    await add_profile(db, source)
    await apply_snapshot(
        db,
        source,
        [record(str(i), f"User{i}", f"u{i}@example.com") for i in range(1, 21)],
    )
    with pytest.raises(AggregationError, match="Deletion guard"):
        await apply_snapshot(
            db,
            source,
            [record(str(i), f"User{i}", f"u{i}@example.com") for i in range(1, 16)],
        )
    accounts = (await db.execute(select(Account))).scalars().all()
    assert len(accounts) == 20
    assert all(a.is_active for a in accounts)


async def test_apply_snapshot_upserts_identities_for_authoritative_source(db: AsyncSession):
    source = make_source(is_authoritative=True)
    db.add(source)
    await db.flush()
    await add_profile(db, source)
    await apply_snapshot(
        db,
        source,
        [
            record("1", "Alice Example", "Alice@Example.com", "Engineering", ["devs"]),
            record("2", "Bob Example", "bob@example.com", "Sales", ["sales"]),
        ],
    )
    identities = (await db.execute(select(Identity))).scalars().all()
    assert len(identities) == 2
    alice = next(i for i in identities if i.username == "alice@example.com")
    assert alice.email == "alice@example.com"
    assert alice.display_name == "Alice Example"
    assert alice.department == "Engineering"
    assert alice.identity_profile_id is not None


async def test_apply_snapshot_skips_identities_when_not_authoritative(db: AsyncSession):
    source = make_source(is_authoritative=False)
    db.add(source)
    await db.flush()
    await apply_snapshot(db, source, [record("1", "Alice", "alice@example.com")])
    identities = (await db.execute(select(Identity))).scalars().all()
    assert identities == []


async def test_apply_snapshot_updates_existing_identity_attributes(db: AsyncSession):
    source = make_source()
    db.add(source)
    await db.flush()
    await add_profile(db, source)
    await apply_snapshot(db, source, [record("1", "Alice", "alice@example.com", "Engineering")])
    await apply_snapshot(
        db, source, [record("1", "Alice Example", "alice@example.com", "Platform")]
    )
    alice = (await db.execute(select(Identity))).scalar_one()
    assert alice.display_name == "Alice Example"
    assert alice.department == "Platform"


async def test_apply_snapshot_links_accounts_to_identities(db: AsyncSession):
    source = make_source()
    db.add(source)
    await db.flush()
    await add_profile(db, source)
    result = await apply_snapshot(
        db, source, [record("1", "Alice", "alice@example.com", "Engineering", ["devs"])]
    )
    account = (await db.execute(select(Account))).scalar_one()
    assert account.identity_id is not None
    assert account.is_orphan is False
    assert result.accounts_linked == 1


async def test_apply_snapshot_preserves_existing_manual_links(db: AsyncSession):
    source = make_source()
    db.add(source)
    await db.flush()
    identity = Identity(username="manual", email="manual@example.com")
    db.add(identity)
    await db.flush()
    await apply_snapshot(db, source, [record("1", "Alice", "alice@example.com")])
    account = (await db.execute(select(Account))).scalar_one()
    account.identity_id = identity.id
    account.is_orphan = False
    await db.flush()
    await apply_snapshot(db, source, [record("1", "Alice", "alice@example.com")])
    account = (await db.execute(select(Account))).scalar_one()
    assert account.identity_id == identity.id


async def test_apply_snapshot_privileged_flag_rises_with_connector_but_never_falls(
    db: AsyncSession,
) -> None:
    """A connector's ``is_privileged`` can mark an entitlement, but a manual admin override wins."""
    # Other tests commit accounts for source id 1 (SQLite reuses ids), so disable the guard.
    source = make_source(delete_guard_percent=100)
    db.add(source)
    await db.flush()
    db.add(
        Entitlement(
            source_id=source.id,
            name="google:role:_SUPER_ADMIN_ROLE_NAME",
            entitlement_type="role",
            is_privileged=True,
        )
    )
    db.add(
        Entitlement(
            source_id=source.id,
            name="google:group:eng@example.com",
            entitlement_type="group",
            is_privileged=True,
        )
    )
    await db.flush()
    await apply_snapshot(
        db,
        source,
        [
            record(
                "u1",
                entitlements=["google:role:_SUPER_ADMIN_ROLE_NAME", "google:group:eng@example.com"],
            ),
        ],
        entitlement_catalog=[
            {
                "name": "google:role:_SUPER_ADMIN_ROLE_NAME",
                "entitlement_type": "role",
                "is_privileged": True,
                "attributes": {},
            },
            # The connector says the group is not privileged; the admin had marked it so.
            {
                "name": "google:group:eng@example.com",
                "entitlement_type": "group",
                "is_privileged": False,
                "attributes": {},
            },
        ],
    )
    entitlements = {e.name: e for e in (await db.execute(select(Entitlement))).scalars()}
    assert entitlements["google:role:_SUPER_ADMIN_ROLE_NAME"].is_privileged is True
    assert entitlements["google:group:eng@example.com"].is_privileged is True
    # A fresh catalog entry the connector flags privileged is created privileged.
    await apply_snapshot(
        db,
        source,
        [record("u2", entitlements=["google:role:Compliance"])],
        entitlement_catalog=[
            {
                "name": "google:role:Compliance",
                "entitlement_type": "role",
                "is_privileged": True,
                "attributes": {},
            },
        ],
    )
    compliance = next(
        e
        for e in (await db.execute(select(Entitlement))).scalars()
        if e.name == "google:role:Compliance"
    )
    assert compliance.is_privileged is True
