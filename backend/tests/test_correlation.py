"""Correlation engine tests: ordered criteria, case-insensitivity, link/unlink."""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account
from app.models.identity import Identity
from app.models.source import DataSource
from app.services.correlation import (
    CorrelationError,
    correlate_source,
    link_account,
    parse_criteria,
    uncorrelated_accounts,
    unlink_account,
)

pytestmark = pytest.mark.asyncio


async def seed(db: AsyncSession) -> DataSource:
    source = DataSource(name="Corp AD", source_type="delimited_file", connector_config={})
    db.add(source)
    db.add_all(
        [
            Identity(username="alice", email="alice@example.com"),
            Identity(username="bob", email="bob@example.com"),
            Identity(username="carol", email="carol@example.com"),
        ]
    )
    await db.flush()
    db.add_all(
        [
            Account(
                source_id=source.id, native_id="1", account_name="alice", email="alice@example.com"
            ),
            Account(
                source_id=source.id, native_id="2", account_name="bob", email="BOB@example.com"
            ),
            Account(
                source_id=source.id, native_id="3", account_name="dave", email="dave@example.com"
            ),
        ]
    )
    await db.flush()
    return source


async def test_correlate_by_email_case_insensitive(db: AsyncSession):
    source = await seed(db)
    linked = await correlate_source(
        db,
        source.id,
        [{"account_attr": "email", "identity_attr": "email", "ignore_case": True}],
    )
    assert linked == 2
    accounts = {a.native_id: a for a in (await db.execute(select(Account))).scalars().all()}
    assert accounts["1"].identity_id is not None
    assert accounts["2"].identity_id is not None
    assert accounts["3"].identity_id is None
    assert accounts["3"].is_orphan is True


async def test_correlate_respects_ordered_criteria(db: AsyncSession):
    source = await seed(db)
    linked = await correlate_source(
        db,
        source.id,
        [
            {"account_attr": "account_name", "identity_attr": "username", "ignore_case": True},
            {"account_attr": "email", "identity_attr": "email", "ignore_case": True},
        ],
    )
    assert linked == 2


async def test_correlate_only_touches_unlinked_accounts(db: AsyncSession):
    source = await seed(db)
    identity = Identity(username="someone", email="someone@example.com")
    db.add(identity)
    await db.flush()
    account = (await db.execute(select(Account).where(Account.native_id == "1"))).scalar_one()
    account.identity_id = identity.id
    account.is_orphan = False
    await db.flush()
    await correlate_source(
        db,
        source.id,
        [{"account_attr": "email", "identity_attr": "email", "ignore_case": True}],
    )
    account = (await db.execute(select(Account).where(Account.native_id == "1"))).scalar_one()
    assert account.identity_id == identity.id


async def test_correlate_with_no_criteria_is_noop(db: AsyncSession):
    source = await seed(db)
    assert await correlate_source(db, source.id, []) == 0
    assert await correlate_source(db, source.id, None) == 0


async def test_correlate_reads_extended_attributes(db: AsyncSession):
    source = await seed(db)
    account = (await db.execute(select(Account).where(Account.native_id == "3"))).scalar_one()
    account.attributes = {"employee_id": "E-99"}
    await db.flush()
    db.add(Identity(username="e-99", email="e99@example.com"))
    await db.flush()
    linked = await correlate_source(
        db,
        source.id,
        [{"account_attr": "employee_id", "identity_attr": "username", "ignore_case": True}],
    )
    assert linked == 1


async def test_parse_criteria_validates_identity_attribute():
    with pytest.raises(CorrelationError):
        parse_criteria([{"account_attr": "email", "identity_attr": "not_an_attr"}])
    with pytest.raises(CorrelationError):
        parse_criteria([{"account_attr": "", "identity_attr": "email"}])
    criteria = parse_criteria([{"account_attr": "email", "identity_attr": "email"}])
    assert criteria[0].ignore_case is True


async def test_case_sensitive_criterion(db: AsyncSession):
    source = await seed(db)
    linked = await correlate_source(
        db,
        source.id,
        [{"account_attr": "email", "identity_attr": "email", "ignore_case": False}],
    )
    assert linked == 1  # only the exact-case match


async def test_manual_link_and_unlink(db: AsyncSession):
    await seed(db)
    account = (await db.execute(select(Account).where(Account.native_id == "3"))).scalar_one()
    identity = (await db.execute(select(Identity).where(Identity.username == "carol"))).scalar_one()
    await link_account(db, account, identity)
    assert account.identity_id == identity.id
    assert account.is_orphan is False
    await unlink_account(db, account)
    assert account.identity_id is None
    assert account.is_orphan is True


async def test_uncorrored_list_and_count(db: AsyncSession):
    source = await seed(db)
    await correlate_source(
        db,
        source.id,
        [{"account_attr": "email", "identity_attr": "email", "ignore_case": True}],
    )
    rows, total = await uncorrelated_accounts(db, source.id)
    assert total == 1
    assert rows[0].native_id == "3"
