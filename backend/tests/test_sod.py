"""Phase I: separation-of-duties matching, evaluation and preventive checks."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account, AccountEntitlement
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.models.mixins import utcnow
from app.models.sod import PolicyViolation, SodPolicy
from app.models.source import DataSource
from app.services.sod.evaluation import evaluate_all, evaluate_policy
from app.services.sod.matching import effective_access, resolve_side, side_hits
from app.services.sod.preventive import check_additions


async def _source(db: AsyncSession, name: str = "src") -> DataSource:
    source = DataSource(name=name, source_type="delimited_file", connector_config={})
    db.add(source)
    await db.flush()
    return source


async def _identity(
    db: AsyncSession, username: str, *, lifecycle_state: str = "active", is_active: bool = True
) -> Identity:
    identity = Identity(
        username=username,
        email=f"{username}@example.com",
        display_name=username.title(),
        lifecycle_state=lifecycle_state,
        is_active=is_active,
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
    is_active: bool = True,
) -> Account:
    account = Account(
        source_id=source.id,
        native_id=native_id,
        account_name=native_id,
        identity_id=identity.id,
        is_active=is_active,
    )
    db.add(account)
    await db.flush()
    for entitlement in entitlements or []:
        db.add(AccountEntitlement(account_id=account.id, entitlement_id=entitlement.id))
    await db.flush()
    return account


async def _policy(
    db: AsyncSession,
    name: str,
    side_a: list[dict],
    side_b: list[dict],
    *,
    enforcement: str = "block",
    severity: str = "medium",
    source_scope: list[int] | None = None,
) -> SodPolicy:
    policy = SodPolicy(
        name=name,
        severity=severity,
        enforcement=enforcement,
        is_active=True,
        side_a=side_a,
        side_b=side_b,
        source_scope=source_scope,
    )
    db.add(policy)
    await db.flush()
    return policy


# ---- matching -----------------------------------------------------------------------------------


async def test_effective_access_uses_active_accounts_only(db: AsyncSession) -> None:
    source = await _source(db)
    alice = await _identity(db, "alice")
    admins = await _entitlement(db, source, "admins")
    developers = await _entitlement(db, source, "developers")
    await _account(db, source, alice, "a1", entitlements=[admins, developers])
    await _account(db, source, alice, "a2", entitlements=[], is_active=False)
    stale = await _entitlement(db, source, "stale")
    # An entitlement held only through an inactive account is out of scope.
    other = await _identity(db, "bob")
    await _account(db, source, other, "b1", entitlements=[stale], is_active=False)

    access = await effective_access(db, {alice.id, other.id})
    assert access[alice.id] == {admins.id, developers.id}
    assert access[other.id] == set()


async def test_resolve_side_members(db: AsyncSession) -> None:
    source = await _source(db)
    admins = await _entitlement(db, source, "admins")
    developers = await _entitlement(db, source, "developers")
    side = await resolve_side(
        db,
        [
            {"type": "entitlement", "entitlement_id": admins.id, "label": "admins"},
            {"type": "entitlement", "entitlement_id": 999999, "label": "missing"},
        ],
    )
    assert side.entitlement_ids == {admins.id}
    assert [member.found for member in side.members] == [True, False]

    # A profile member matches only when every entitlement is held (Phase E membership).
    from app.models.access_profile import AccessProfile, access_profile_entitlements

    profile = AccessProfile(name="p", source_id=source.id)
    db.add(profile)
    await db.flush()
    await db.execute(
        access_profile_entitlements.insert().values(
            access_profile_id=profile.id, entitlement_id=admins.id
        )
    )
    await db.execute(
        access_profile_entitlements.insert().values(
            access_profile_id=profile.id, entitlement_id=developers.id
        )
    )
    await db.flush()
    side = await resolve_side(
        db, [{"type": "access_profile", "access_profile_id": profile.id, "label": "p"}]
    )
    assert side.entitlement_ids == {admins.id, developers.id}
    member = side.members[0]
    assert member.matches({admins.id, developers.id}) is True
    assert member.matches({admins.id}) is False


async def test_side_hits_evidence_shape(db: AsyncSession) -> None:
    source = await _source(db)
    admins = await _entitlement(db, source, "admins")
    side = await resolve_side(
        db, [{"type": "entitlement", "entitlement_id": admins.id, "label": "admins"}]
    )
    hits = side_hits({admins.id}, side)
    assert hits == {admins.id: ["admins"]}
    assert side_hits(set(), side) == {}


# ---- evaluation ---------------------------------------------------------------------------------


async def test_evaluation_creates_then_resolves(db: AsyncSession) -> None:
    source = await _source(db)
    admins = await _entitlement(db, source, "admins")
    finance = await _entitlement(db, source, "finance")
    alice = await _identity(db, "alice")
    await _account(db, source, alice, "a1", entitlements=[admins])
    policy = await _policy(
        db,
        "admins vs finance",
        [{"type": "entitlement", "entitlement_id": admins.id, "label": "admins"}],
        [{"type": "entitlement", "entitlement_id": finance.id, "label": "finance"}],
    )

    result = await evaluate_policy(db, policy)
    assert result.opened == 0  # only admins side holds; no conflict
    # Grant finance through a second account.
    await _account(db, source, alice, "a2", entitlements=[finance])
    await db.flush()
    result = await evaluate_policy(db, policy)
    assert result.opened == 1
    violations = (
        (await db.execute(select(PolicyViolation).where(PolicyViolation.policy_id == policy.id)))
        .scalars()
        .all()
    )
    assert len(violations) == 1
    assert violations[0].status == "open"
    evidence = violations[0].evidence
    assert {item["entitlement_name"] for item in evidence["side_a"]} == {"admins"}
    assert {item["entitlement_name"] for item in evidence["side_b"]} == {"finance"}

    # Remove the finance account; the violation resolves.
    account_id = await db.scalar(select(Account.id).where(Account.native_id == "a2"))
    await db.execute(delete(AccountEntitlement).where(AccountEntitlement.account_id == account_id))
    await db.flush()
    result = await evaluate_policy(db, policy)
    assert result.resolved == 1
    await db.flush()
    assert violations[0].status == "resolved"


async def test_evaluation_idempotent(db: AsyncSession) -> None:
    source = await _source(db)
    admins = await _entitlement(db, source, "admins")
    finance = await _entitlement(db, source, "finance")
    alice = await _identity(db, "alice")
    await _account(db, source, alice, "a1", entitlements=[admins, finance])
    policy = await _policy(
        db,
        "admins vs finance",
        [{"type": "entitlement", "entitlement_id": admins.id, "label": "admins"}],
        [{"type": "entitlement", "entitlement_id": finance.id, "label": "finance"}],
    )
    first = await evaluate_policy(db, policy)
    assert first.opened == 1
    second = await evaluate_policy(db, policy)
    assert second.opened == 0 and second.updated == 0 and second.resolved == 0


async def test_evaluation_ack_expiry_reopens(db: AsyncSession) -> None:
    source = await _source(db)
    admins = await _entitlement(db, source, "admins")
    finance = await _entitlement(db, source, "finance")
    alice = await _identity(db, "alice")
    await _account(db, source, alice, "a1", entitlements=[admins, finance])
    policy = await _policy(
        db,
        "admins vs finance",
        [{"type": "entitlement", "entitlement_id": admins.id, "label": "admins"}],
        [{"type": "entitlement", "entitlement_id": finance.id, "label": "finance"}],
    )
    await evaluate_policy(db, policy)
    violation = (
        await db.execute(select(PolicyViolation).where(PolicyViolation.policy_id == policy.id))
    ).scalar_one()
    violation.status = "acknowledged"
    violation.ack_until = utcnow() + timedelta(days=30)
    await db.flush()
    # Still present and not expired: acknowledged stays acknowledged.
    await evaluate_policy(db, policy)
    await db.flush()
    assert violation.status == "acknowledged"
    # Expired: reopens.
    violation.ack_until = utcnow() - timedelta(days=1)
    await db.flush()
    await evaluate_policy(db, policy)
    await db.flush()
    assert violation.status == "open"


async def test_evaluation_source_scope(db: AsyncSession) -> None:
    source_a = await _source(db, "A")
    source_b = await _source(db, "B")
    admins = await _entitlement(db, source_a, "admins")
    finance = await _entitlement(db, source_a, "finance")
    alice = await _identity(db, "alice")
    await _account(db, source_a, alice, "a1", entitlements=[admins, finance])
    # Bob holds both sides but only on source B, which the policy scopes out.
    bob = await _identity(db, "bob")
    admins_b = await _entitlement(db, source_b, "admins")
    finance_b = await _entitlement(db, source_b, "finance")
    await _account(db, source_b, bob, "b1", entitlements=[admins_b, finance_b])

    policy = await _policy(
        db,
        "admins vs finance (A only)",
        [{"type": "entitlement", "entitlement_id": admins.id, "label": "admins"}],
        [{"type": "entitlement", "entitlement_id": finance.id, "label": "finance"}],
        source_scope=[source_a.id],
    )
    await evaluate_all(db)
    rows = (
        (await db.execute(select(PolicyViolation).where(PolicyViolation.policy_id == policy.id)))
        .scalars()
        .all()
    )
    assert {row.identity_id for row in rows} == {alice.id}


# ---- preventive ---------------------------------------------------------------------------------


async def test_check_additions_block_and_warn(db: AsyncSession) -> None:
    source = await _source(db)
    admins = await _entitlement(db, source, "admins")
    finance = await _entitlement(db, source, "finance")
    alice = await _identity(db, "alice")
    await _account(db, source, alice, "a1", entitlements=[admins])

    await _policy(
        db,
        "block policy",
        [{"type": "entitlement", "entitlement_id": admins.id, "label": "admins"}],
        [{"type": "entitlement", "entitlement_id": finance.id, "label": "finance"}],
        enforcement="block",
    )
    await _policy(
        db,
        "warn policy",
        [{"type": "entitlement", "entitlement_id": admins.id, "label": "admins"}],
        [{"type": "entitlement", "entitlement_id": finance.id, "label": "finance"}],
        enforcement="warn",
    )
    check = await check_additions(db, identity_id=alice.id, added_entitlement_ids={finance.id})
    assert check.blocked is True
    assert {item["policy_name"] for item in check.blocking} == {"block policy"}
    assert {item["policy_name"] for item in check.warning} == {"warn policy"}
    assert {item["policy_name"] for item in check.conflicts} == {"block policy", "warn policy"}
    # A flat conflict carries the documented keys.
    assert set(check.conflicts[0]) == {
        "policy_id",
        "policy_name",
        "severity",
        "enforcement",
        "evidence",
    }


async def test_check_additions_inactive_policy_ignored(db: AsyncSession) -> None:
    source = await _source(db)
    admins = await _entitlement(db, source, "admins")
    finance = await _entitlement(db, source, "finance")
    alice = await _identity(db, "alice")
    await _account(db, source, alice, "a1", entitlements=[admins])
    policy = await _policy(
        db,
        "inactive",
        [{"type": "entitlement", "entitlement_id": admins.id, "label": "admins"}],
        [{"type": "entitlement", "entitlement_id": finance.id, "label": "finance"}],
    )
    policy.is_active = False
    await db.flush()
    check = await check_additions(db, identity_id=alice.id, added_entitlement_ids={finance.id})
    assert check.conflicts == []
