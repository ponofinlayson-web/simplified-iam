"""Aggregation engine: apply a parsed snapshot to accounts, entitlements and identities.

All work happens in the caller's transaction; the deletion guard raises before any write.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account, AccountEntitlement
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.models.identity_profile import IdentityProfile
from app.models.mixins import utcnow
from app.models.source import DataSource
from app.services import precedence
from app.services.connectors.delimited_file import MappedRecord
from app.services.correlation import correlate_source
from app.services.identity_attributes import apply_transform, record_attr


class AggregationError(RuntimeError):
    """Raised when a snapshot cannot be applied safely."""


@dataclass
class ApplyResult:
    """Counters describing what apply_snapshot changed."""

    accounts_seen: int = 0
    accounts_created: int = 0
    accounts_updated: int = 0
    accounts_missing: int = 0
    entitlements_created: int = 0
    entitlements_seen: int = 0
    identities_created: int = 0
    identities_updated: int = 0
    accounts_linked: int = 0
    entries_skipped: int = 0
    logs: list[str] = field(default_factory=list)

    def as_stats(self) -> dict[str, int]:
        """Return the stats dict persisted on the SyncRun."""
        return {
            "accounts_seen": self.accounts_seen,
            "accounts_created": self.accounts_created,
            "accounts_updated": self.accounts_updated,
            "accounts_missing": self.accounts_missing,
            "entitlements_created": self.entitlements_created,
            "entitlements_seen": self.entitlements_seen,
            "identities_created": self.identities_created,
            "identities_updated": self.identities_updated,
            "accounts_linked": self.accounts_linked,
            "entries_skipped": self.entries_skipped,
        }


def check_delete_guard(existing_count: int, missing_count: int, delete_guard_percent: int) -> None:
    """Raise when the missing-account ratio exceeds the configured guard."""
    if existing_count <= 0 or missing_count <= 0:
        return
    ratio = (missing_count / existing_count) * 100
    if ratio > delete_guard_percent:
        raise AggregationError(
            f"Deletion guard tripped: {missing_count} of {existing_count} accounts "
            f"({ratio:.1f}%) are missing from the snapshot, above the "
            f"{delete_guard_percent}% threshold. No changes were applied."
        )


def _apply_transform(value: Any, transform: str) -> Any:
    """Apply a profile transform (the aggregation-facing alias of the shared normaliser)."""
    return apply_transform(value, transform)


def _record_attr(record: MappedRecord, name: str) -> Any:
    """Resolve a source attribute (kept as the aggregation-facing alias of the shared helper)."""
    return record_attr(record, name)


async def _load_identities(db: AsyncSession) -> dict[str, Identity]:
    rows = (await db.execute(select(Identity))).scalars().all()
    index: dict[str, Identity] = {}
    for identity in rows:
        for key in (identity.username, identity.email):
            if key:
                index.setdefault(str(key).strip().lower(), identity)
    return index


async def upsert_identities(
    db: AsyncSession,
    source: DataSource,
    profile: IdentityProfile,
    records: list[MappedRecord],
    identities: dict[str, Identity],
    result: ApplyResult,
) -> None:
    """Create/update identities from an authoritative source's records (precedence-aware)."""
    await precedence.upsert_identities(db, source, profile, records, identities, result)


async def apply_snapshot(
    db: AsyncSession,
    source: DataSource,
    records: list[MappedRecord],
    *,
    entitlement_type: str = "group",
    entitlement_catalog: list[dict[str, Any]] | None = None,
    run_id: int | None = None,
) -> ApplyResult:
    """Apply a full account snapshot for a source inside one transaction."""
    result = ApplyResult()
    result.accounts_seen = len(records)
    now = utcnow()

    existing_accounts = (
        (await db.execute(select(Account).where(Account.source_id == source.id))).scalars().all()
    )
    snapshot_ids = {record.native_id for record in records}
    missing = [account for account in existing_accounts if account.native_id not in snapshot_ids]
    result.accounts_missing = len(missing)
    check_delete_guard(len(existing_accounts), len(missing), source.delete_guard_percent)

    entitlements = (
        (await db.execute(select(Entitlement).where(Entitlement.source_id == source.id)))
        .scalars()
        .all()
    )
    entitlement_by_name = {entitlement.name: entitlement for entitlement in entitlements}
    seen_entitlements: set[str] = set()

    account_by_native = {account.native_id: account for account in existing_accounts}
    for record in records:
        account = account_by_native.get(record.native_id)
        if account is None:
            account = Account(
                source_id=source.id,
                native_id=record.native_id,
                first_seen_at=now,
                is_orphan=True,
            )
            db.add(account)
            result.accounts_created += 1
        else:
            result.accounts_updated += 1
        account.account_name = record.account_name or account.account_name
        account.display_name = record.display_name or account.display_name
        account.email = record.email or account.email
        account.attributes = dict(record.attributes)
        account.is_active = bool(record.attributes.get("is_active", True))
        account.last_seen_at = now
        account_by_native[record.native_id] = account
    await db.flush()

    for record in records:
        account = account_by_native[record.native_id]
        for name in record.entitlements:
            seen_entitlements.add(name)
            entitlement = entitlement_by_name.get(name)
            if entitlement is None:
                entitlement = Entitlement(
                    source_id=source.id,
                    name=name,
                    display_name=name,
                    entitlement_type=record.entitlement_types.get(name, entitlement_type),
                    first_seen_at=now,
                )
                db.add(entitlement)
                entitlement_by_name[name] = entitlement
                result.entitlements_created += 1
            entitlement.last_seen_at = now
            # A privileged entitlement column raises the flag (verified export schema);
            # never lowered here — de-selecting a privileged column in the staged schema
            # cannot silently un-privilege access that a catalog link or connector flagged.
            if name in record.privileged_entitlements:
                entitlement.is_privileged = True
    for entry in entitlement_catalog or []:
        name = str(entry.get("name") or "").strip()
        if not name:
            continue
        seen_entitlements.add(name)
        entry_type = str(entry.get("entitlement_type") or entitlement_type)
        entitlement = entitlement_by_name.get(name)
        if entitlement is None:
            entitlement = Entitlement(
                source_id=source.id,
                name=name,
                display_name=str(entry.get("display_name") or name),
                description=entry.get("description"),
                entitlement_type=entry_type,
                attributes=dict(entry.get("attributes") or {}),
                first_seen_at=now,
            )
            db.add(entitlement)
            entitlement_by_name[name] = entitlement
            result.entitlements_created += 1
        else:
            entitlement.entitlement_type = entry_type
            if entry.get("attributes"):
                entitlement.attributes = dict(entry["attributes"])
        if not entitlement.display_name or entitlement.display_name == entitlement.name:
            entitlement.display_name = str(entry.get("display_name") or entitlement.name)
        if entry.get("description") and not entitlement.description:
            entitlement.description = str(entry["description"])
        # A connector may *raise* privilege (Google admin roles); never lower it — a manual
        # override or a catalog link stays authoritative (decisions.md, Phase O).
        if entry.get("is_privileged"):
            entitlement.is_privileged = True
        entitlement.last_seen_at = now
    await db.flush()
    result.entitlements_seen = len(seen_entitlements)

    for record in records:
        account = account_by_native[record.native_id]
        await db.execute(
            delete(AccountEntitlement).where(AccountEntitlement.account_id == account.id)
        )
        # A connector may list the same entitlement name more than once for an account
        # (e.g. a group and a directory role share a displayName). The junction table is
        # UNIQUE(account_id, entitlement_id), so dedupe here before inserting.
        for name in dict.fromkeys(record.entitlements):
            entitlement = entitlement_by_name[name]
            await db.execute(
                AccountEntitlement.__table__.insert().values(
                    account_id=account.id, entitlement_id=entitlement.id
                )
            )

    for account in missing:
        account.is_active = False

    if source.is_authoritative:
        profile = await db.scalar(
            select(IdentityProfile).where(IdentityProfile.source_id == source.id)
        )
        if profile is not None:
            identities = await _load_identities(db)
            await upsert_identities(db, source, profile, records, identities, result)
            await db.flush()

    linked = await correlate_source(db, source.id, source.correlation_config)
    if not linked and source.is_authoritative:
        linked = await _link_authoritative_fallback(db, records, account_by_native)
    result.accounts_linked = linked
    await db.flush()
    return result


async def _link_authoritative_fallback(
    db: AsyncSession,
    records: list[MappedRecord],
    account_by_native: dict[str, Account],
) -> int:
    """Best-effort link of authoritative accounts by email, name or native id."""
    identities = await _load_identities(db)
    by_email = {
        str(identity.email).strip().lower(): identity
        for identity in identities.values()
        if identity.email
    }
    linked = 0
    for record in records:
        account = account_by_native.get(record.native_id)
        if account is None or account.identity_id is not None:
            continue
        match = (
            by_email.get((record.email or "").strip().lower())
            or identities.get((record.account_name or "").strip().lower())
            or identities.get(record.native_id.strip().lower())
        )
        if match is not None:
            account.identity_id = match.id
            account.is_orphan = False
            linked += 1
    return linked
