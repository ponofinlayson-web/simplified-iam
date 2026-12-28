"""Phase I: risk signal activity parsing, classification and scoring."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account, AccountEntitlement
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.models.mixins import utcnow
from app.models.risk import RiskSignal
from app.models.source import DataSource
from app.services.risk.activity import days_since, parse_activity
from app.services.risk.engine import (
    account_type_for,
    evaluate,
    evaluate_identity,
    get_settings,
    level_for_score,
    score_for_signals,
)

FILETIME_EPOCH = datetime(1601, 1, 1)


def _filetime_for(stamp: datetime) -> int:
    return int((stamp - FILETIME_EPOCH).total_seconds() * 10**7)


# ---- activity parsing ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "fmt", "expected"),
    [
        ("2024-05-01T10:20:30Z", "auto", datetime(2024, 5, 1, 10, 20, 30)),
        ("2024-05-01 10:20:30", "auto", datetime(2024, 5, 1, 10, 20, 30)),
        ("2024-05-01T10:20:30.5+02:00", "auto", datetime(2024, 5, 1, 8, 20, 30, 500000)),
        ("2024-05-01", "date", datetime(2024, 5, 1)),
        ("2024-05-01", "auto", datetime(2024, 5, 1)),
        (str(_filetime_for(datetime(2020, 1, 1))), "filetime", datetime(2020, 1, 1)),
        ("1609459200", "unix_seconds", datetime(2021, 1, 1)),
        ("garbage", "auto", None),
        ("", "auto", None),
        (None, "auto", None),
        ("never", "auto", None),
    ],
)
def test_parse_activity(value, fmt, expected) -> None:
    assert parse_activity(value, fmt) == expected


def test_future_activity_is_not_dormant() -> None:
    future = utcnow() + timedelta(days=10)
    assert days_since(future, now=utcnow()) == 0


def test_unknown_activity_is_none_days() -> None:
    assert days_since(None, now=utcnow()) is None


# ---- classification ------------------------------------------------------------------------------


def test_account_type_manual_flag_wins() -> None:
    patterns = ["^svc"]

    class IdentityLike:
        account_type = None
        username = "svc-backup"

    auto = IdentityLike()
    assert account_type_for(auto, patterns, []) == "service"

    auto.account_type = "person"
    assert account_type_for(auto, patterns, []) == "person"  # manual person overrides the pattern

    auto.account_type = "service"
    assert account_type_for(auto, patterns, []) == "service"


# ---- score / level -------------------------------------------------------------------------------


def test_score_for_signals_caps_at_100() -> None:
    from app.services.risk.engine import Signal

    signals = [
        Signal("dormant_account", "medium", 60, {}),
        Signal("leaver_with_access", "high", 40, {}),
    ]
    assert score_for_signals(signals) == 100


def test_level_thresholds() -> None:
    class Settings:
        medium_threshold = 25
        high_threshold = 50

    assert level_for_score(0, Settings()) == "none"
    assert level_for_score(10, Settings()) == "low"
    assert level_for_score(30, Settings()) == "medium"
    assert level_for_score(60, Settings()) == "high"


# ---- risk engine (integration) -------------------------------------------------------------------


async def _source(db: AsyncSession, name: str = "src") -> DataSource:
    source = DataSource(name=name, source_type="delimited_file", connector_config={})
    db.add(source)
    await db.flush()
    return source


async def _identity(
    db: AsyncSession,
    username: str,
    *,
    lifecycle_state: str = "active",
    is_active: bool = True,
    account_type: str | None = None,
) -> Identity:
    identity = Identity(
        username=username,
        email=f"{username}@example.com",
        display_name=username.title(),
        lifecycle_state=lifecycle_state,
        is_active=is_active,
        account_type=account_type,
    )
    db.add(identity)
    await db.flush()
    return identity


async def _entitlement(
    db: AsyncSession, source: DataSource, name: str, *, privileged: bool = False
) -> Entitlement:
    entitlement = Entitlement(source_id=source.id, name=name, is_privileged=privileged)
    db.add(entitlement)
    await db.flush()
    return entitlement


async def _account(
    db: AsyncSession,
    source: DataSource,
    identity: Identity,
    native_id: str,
    *,
    entitlements: list[Entitlement] | None = None,
    attributes: dict | None = None,
    is_active: bool = True,
) -> Account:
    account = Account(
        source_id=source.id,
        native_id=native_id,
        account_name=native_id,
        identity_id=identity.id,
        attributes=attributes or {},
        is_active=is_active,
    )
    db.add(account)
    await db.flush()
    for entitlement in entitlements or []:
        db.add(AccountEntitlement(account_id=account.id, entitlement_id=entitlement.id))
    await db.flush()
    return account


async def test_evaluate_privileged_exposure_threshold_and_severity(db: AsyncSession) -> None:
    source = await _source(db)
    source.connector_config = {}  # no activity data
    alice = await _identity(db, "alice")
    privileged = [await _entitlement(db, source, f"priv-{i}", privileged=True) for i in range(6)]
    await _account(db, source, alice, "a1", entitlements=privileged)

    settings = await get_settings(db)
    risk = await evaluate_identity(db, alice, settings=settings, now=utcnow())
    signals = {signal.signal: signal for signal in risk.signals}
    assert "privileged_exposure" in signals
    exposure = signals["privileged_exposure"]
    assert exposure.severity == "medium"  # 6 >= threshold 5 but < 2× threshold 10
    assert exposure.details["count"] == 6

    # 10 privileged entitlements → high (>= 2× threshold).
    account_id = await db.scalar(select(Account.id).where(Account.native_id == "a1"))
    for i in range(6, 10):
        privileged.append(await _entitlement(db, source, f"priv-{i}", privileged=True))
        db.add(AccountEntitlement(account_id=account_id, entitlement_id=privileged[-1].id))
    await db.flush()
    risk = await evaluate_identity(db, alice, settings=settings, now=utcnow())
    exposure = {s.signal: s for s in risk.signals}["privileged_exposure"]
    assert exposure.severity == "high"


async def test_evaluate_dormant_and_leaver_signals(db: AsyncSession) -> None:
    source = await _source(db)
    source.connector_config = {"activity_attribute": "last_logon", "activity_format": "auto"}
    await db.flush()
    alice = await _identity(db, "alice")
    await _account(
        db,
        source,
        alice,
        "a1",
        attributes={"last_logon": (utcnow() - timedelta(days=200)).isoformat()},
    )
    settings = await get_settings(db)
    risk = await evaluate_identity(db, alice, settings=settings, now=utcnow())
    assert {s.signal for s in risk.signals} == {"dormant_account"}

    # A leaver with access fires the leaver signal (high).
    bob = await _identity(db, "bob", lifecycle_state="terminated")
    await _account(db, source, bob, "b1")
    source2 = await _source(db, "src2")
    ent = await _entitlement(db, source2, "something")
    await _account(db, source2, bob, "b2", entitlements=[ent])
    risk = await evaluate_identity(db, bob, settings=settings, now=utcnow())
    signals = {s.signal for s in risk.signals}
    assert "leaver_with_access" in signals


async def test_evaluate_service_account_signals(db: AsyncSession) -> None:
    source = await _source(db)
    source.connector_config = {"activity_attribute": "last_logon", "activity_format": "auto"}
    await db.flush()
    priv = await _entitlement(db, source, "admin-role", privileged=True)
    svc = await _identity(db, "svc-backup", account_type="service")
    await _account(
        db,
        source,
        svc,
        "svc1",
        entitlements=[priv],
        attributes={"last_logon": (utcnow() - timedelta(days=200)).isoformat()},
    )
    settings = await get_settings(db)
    risk = await evaluate_identity(db, svc, settings=settings, now=utcnow())
    signals = {s.signal: s for s in risk.signals}
    assert "service_account_privileged" in signals
    assert signals["service_account_privileged"].details.get("manual_flag") is True
    assert "service_account_dormant" in signals


async def test_evaluate_upsert_resolve(db: AsyncSession) -> None:
    source = await _source(db)
    source.connector_config = {"activity_attribute": "last_logon", "activity_format": "auto"}
    await db.flush()
    alice = await _identity(db, "alice")
    await _account(
        db,
        source,
        alice,
        "a1",
        attributes={"last_logon": (utcnow() - timedelta(days=200)).isoformat()},
    )
    outcome = await evaluate(db, identity_ids={alice.id})
    assert outcome.evaluated == 1 and outcome.opened == 1
    alice.risk_score = outcome.identities[0].score
    await db.flush()

    # Re-run: no change (idempotent), cached columns unchanged.
    outcome2 = await evaluate(db, identity_ids={alice.id})
    assert outcome2.opened == 0 and outcome2.resolved == 0 and outcome2.updated == 0

    # Recovery: the account gets a recent activity → signal resolves.
    account = (
        await db.execute(select(Account).where(Account.identity_id == alice.id))
    ).scalar_one()
    account.attributes = {"last_logon": utcnow().isoformat()}
    await db.flush()
    outcome3 = await evaluate(db, identity_ids={alice.id})
    assert outcome3.resolved == 1
    await db.flush()
    active = (
        (
            await db.execute(
                select(RiskSignal).where(
                    RiskSignal.identity_id == alice.id, RiskSignal.resolved_at.is_(None)
                )
            )
        )
        .scalars()
        .all()
    )
    assert active == []
