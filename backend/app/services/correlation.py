"""Correlation engine: ordered criteria, manual link/unlink, uncorrelated queries."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account
from app.models.identity import Identity
from app.services.identity_attributes import scalar

IDENTITY_ATTRS = (
    "username",
    "email",
    "display_name",
    "first_name",
    "last_name",
    "department",
    "title",
    "location",
)


class CorrelationError(ValueError):
    """Raised when correlation configuration is invalid."""


@dataclass
class Criterion:
    """A single ordered correlation criterion."""

    account_attr: str
    identity_attr: str
    ignore_case: bool = True

    def normalize(self, value: Any) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        if not text:
            return None
        return text.lower() if self.ignore_case else text


def parse_criteria(raw: list[dict[str, Any]] | None) -> list[Criterion]:
    """Parse and validate raw correlation criteria."""
    criteria: list[Criterion] = []
    for item in raw or []:
        account_attr = str(item.get("account_attr", "")).strip()
        identity_attr = str(item.get("identity_attr", "")).strip()
        if not account_attr or not identity_attr:
            raise CorrelationError("Correlation criteria need account_attr and identity_attr")
        if identity_attr not in IDENTITY_ATTRS:
            raise CorrelationError(f"Unsupported identity attribute '{identity_attr}'")
        criteria.append(
            Criterion(
                account_attr=account_attr,
                identity_attr=identity_attr,
                ignore_case=bool(item.get("ignore_case", True)),
            )
        )
    return criteria


def account_attr_value(account: Account, attr: str) -> str | None:
    """Resolve an account attribute by name (core column or extended attribute).

    Returns a clean scalar: a directory account's ``attributes`` JSON keeps multi-valued
    attributes as lists, and a correlation key must not become ``"['jdoe@…']"``.
    """
    direct = {
        "native_id": account.native_id,
        "account_name": account.account_name,
        "display_name": account.display_name,
        "email": account.email,
    }
    key = attr.strip()
    value = direct.get(key)
    if value is None:
        attributes = account.attributes or {}
        if key in attributes:
            value = attributes[key]
        else:
            lowered = key.lower()
            for candidate, raw in attributes.items():
                if candidate.lower() == lowered:
                    value = raw
                    break
    return scalar(value)


def identity_attr_value(identity: Identity, attr: str) -> Any:
    """Resolve an identity attribute by name."""
    return getattr(identity, attr, None)


def _identity_index(
    identities: list[Identity], attr: str, ignore_case: bool
) -> dict[str, Identity]:
    index: dict[str, Identity] = {}
    for identity in identities:
        value = getattr(identity, attr, None)
        if value is None or str(value).strip() == "":
            continue
        key = str(value).strip()
        if ignore_case:
            key = key.lower()
        index.setdefault(key, identity)
    return index


async def correlate_source(
    db: AsyncSession,
    source_id: int,
    raw_criteria: list[dict[str, Any]] | None,
) -> int:
    """Link unlinked accounts on a source to identities using ordered criteria."""
    criteria = parse_criteria(raw_criteria)
    if not criteria:
        return 0
    accounts = (
        (
            await db.execute(
                select(Account).where(Account.source_id == source_id, Account.identity_id.is_(None))
            )
        )
        .scalars()
        .all()
    )
    if not accounts:
        return 0
    identities = (await db.execute(select(Identity))).scalars().all()
    indexes = [
        (criterion, _identity_index(identities, criterion.identity_attr, criterion.ignore_case))
        for criterion in criteria
    ]
    linked = 0
    for account in accounts:
        for criterion, index in indexes:
            value = criterion.normalize(account_attr_value(account, criterion.account_attr))
            if value is None:
                continue
            match = index.get(value)
            if match is not None:
                account.identity_id = match.id
                account.is_orphan = False
                linked += 1
                break
    await db.flush()
    return linked


async def link_account(db: AsyncSession, account: Account, identity: Identity) -> Account:
    """Manually link an account to an identity."""
    account.identity_id = identity.id
    account.is_orphan = False
    await db.flush()
    return account


async def unlink_account(db: AsyncSession, account: Account) -> Account:
    """Manually unlink an account from its identity."""
    account.identity_id = None
    account.is_orphan = True
    await db.flush()
    return account


async def uncorrelated_accounts(
    db: AsyncSession, source_id: int | None = None, limit: int = 100, offset: int = 0
) -> tuple[list[Account], int]:
    """List uncorrelated (orphan) accounts, optionally scoped to a source."""
    query = select(Account).where(Account.identity_id.is_(None))
    if source_id is not None:
        query = query.where(Account.source_id == source_id)
    total = len((await db.execute(query)).scalars().all())
    rows = (
        (await db.execute(query.order_by(Account.id.asc()).limit(limit).offset(offset)))
        .scalars()
        .all()
    )
    return list(rows), total


async def uncorrelated_count(db: AsyncSession, source_id: int | None = None) -> int:
    """Count uncorrelated accounts."""
    query = select(Account.id).where(Account.identity_id.is_(None))
    if source_id is not None:
        query = query.where(Account.source_id == source_id)
    return len((await db.execute(query)).scalars().all())
