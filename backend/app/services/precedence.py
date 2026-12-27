"""Authoritative precedence: which authoritative source supplies an identity's attributes.

The rule is strict top-wins. An identity's attributes (and manager) come from the
**highest-precedence authoritative source in which it has a correlated account**. A lower
source never writes identity attributes, and a value the top source does not carry stays
empty rather than being filled from further down: clarity of provenance beats completeness.

Sync and recompute share one code path (:func:`apply_profile`), so the result of a reorder is
exactly what a fresh sync of the winning source would have produced.
"""

from __future__ import annotations

import logging
from ast import literal_eval
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account
from app.models.identity import Identity
from app.models.identity_profile import IdentityProfile
from app.models.identity_settings import IdentitySettings
from app.models.mixins import utcnow
from app.models.source import DataSource
from app.services.identity_attributes import (
    AccountRecord,
    identity_key,
    mapped_value,
    scalar,
)

MAX_IDENTITIES = 100_000

logger = logging.getLogger("simplified-iam.precedence")

MAX_RECOMPUTE_IDENTITIES = 100_000

# Identity fields a profile mapping may write. ``username`` is the key and is never rewritten.
MAPPED_IDENTITY_FIELDS = (
    "display_name",
    "first_name",
    "last_name",
    "email",
    "department",
    "title",
    "location",
)

# Employment statuses that keep an identity working but are not the plain ``active``.
ACTIVE_EMPLOYMENT_STATUSES = frozenset({"active", "sabbatical", "secondment", "probation"})
LEAVER_STATES = {"terminated": "terminated", "fired": "terminated", "dismissed": "terminated"}


def lifecycle_from_status(status: str | None) -> tuple[str, bool]:
    """``(lifecycle_state, is_active)`` for an HR employment status.

    ``active``, the leave variants (``leave``, ``on_leave``, ``parental leave``, …) and the
    other employed statuses stay active employees; anything else (``terminated``,
    ``inactive``, ``retired``, …) is a leaver. An empty status leaves the identity untouched
    so a source that does not carry the column cannot deactivate everybody.
    """
    text = (status or "").strip().lower().replace("-", "_").replace(" ", "_")
    if not text:
        return "", True
    if "leave" in text:
        return "leave", True
    if text in ACTIVE_EMPLOYMENT_STATUSES:
        return "active", True
    return LEAVER_STATES.get(text, "inactive"), False


@dataclass
class RecomputeResult:
    """Counters for one recompute run."""

    identities: int = 0
    attribute_source_changed: int = 0
    manager_changed: int = 0
    value_changes: int = 0
    changes: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "identities": self.identities,
            "attribute_source_changed": self.attribute_source_changed,
            "manager_changed": self.manager_changed,
            "value_changes": self.value_changes,
        }


async def load_settings(db: AsyncSession) -> IdentitySettings:
    """Load (or create) the identity settings singleton."""
    row = await db.get(IdentitySettings, 1)
    if row is None:
        row = IdentitySettings(id=1, source_order=[], updated_by="system")
        db.add(row)
        await db.flush()
    return row


async def authoritative_sources(db: AsyncSession) -> list[DataSource]:
    return list(
        (
            await db.execute(
                select(DataSource)
                .where(DataSource.is_authoritative.is_(True))
                .order_by(DataSource.id)
            )
        )
        .scalars()
        .all()
    )


def normalize_order(requested: list[Any], authoritative_ids: list[int]) -> list[int]:
    """Return the canonical order: every authoritative source exactly once, in the given order.

    Unknown and non-authoritative ids are dropped; missing authoritative sources are appended
    in id order. The stored order can therefore never disagree with the sources themselves.
    """
    valid = set(authoritative_ids)
    order: list[int] = []
    for value in requested or []:
        try:
            source_id = int(value)
        except (TypeError, ValueError):
            continue
        if source_id in valid and source_id not in order:
            order.append(source_id)
    for source_id in sorted(valid):
        if source_id not in order:
            order.append(source_id)
    return order


async def current_order(db: AsyncSession) -> list[int]:
    """The stored precedence order, normalised against the current authoritative sources."""
    row = await load_settings(db)
    sources = await authoritative_sources(db)
    return normalize_order(list(row.source_order or []), [source.id for source in sources])


async def precedence_rank(db: AsyncSession) -> dict[int, int]:
    """Map authoritative source id → 1-based precedence rank."""
    return {source_id: index + 1 for index, source_id in enumerate(await current_order(db))}


async def save_order(
    db: AsyncSession, source_ids: list[Any], *, actor: str
) -> tuple[IdentitySettings, list[int]]:
    """Validate and persist a new order (normalised)."""
    sources = await authoritative_sources(db)
    order = normalize_order(list(source_ids or []), [source.id for source in sources])
    row = await load_settings(db)
    row.source_order = order
    row.updated_by = actor
    row.updated_at = utcnow()
    await db.flush()
    return row, order


async def normalize_after_source_change(
    db: AsyncSession, *, source_id: int | None = None, actor: str = "system"
) -> list[int]:
    """Re-normalise the order after a source was created, deleted or flagged.

    Identities with an account on the changed source (plus any that have no attribute source
    yet) are recomputed so provenance follows the new order.
    """
    row = await load_settings(db)
    sources = await authoritative_sources(db)
    before = list(row.source_order or [])
    order = normalize_order(before, [source.id for source in sources])
    if order != [int(item) for item in before if str(item).isdigit()]:
        row.source_order = order
        row.updated_by = actor
        row.updated_at = utcnow()
        await db.flush()
    affected: set[int] = set()
    if source_id is not None:
        rows = (
            await db.execute(select(Account.identity_id).where(Account.source_id == source_id))
        ).all()
        affected = {int(identity_id) for (identity_id,) in rows if identity_id is not None}
    affected |= set(await identities_without_source(db))
    if affected:
        await recompute_identities(db, sorted(affected), log=False)
    return order


async def _profiles_by_source(
    db: AsyncSession, source_ids: list[int]
) -> dict[int, IdentityProfile]:
    if not source_ids:
        return {}
    rows = (
        (await db.execute(select(IdentityProfile).where(IdentityProfile.source_id.in_(source_ids))))
        .scalars()
        .all()
    )
    return {profile.source_id: profile for profile in rows}


async def _top_source_with_account(
    db: AsyncSession,
    identity_ids: list[int],
    order: list[int],
    *,
    extra: dict[int, int] | None = None,
) -> dict[int, int]:
    """For each identity, the highest-precedence authoritative source it has an account on.

    ``extra`` adds (identity → source) pairs the database does not know yet — during a sync
    the accounts of the syncing source may still be uncorrelated.
    """
    result: dict[int, int] = {}
    if not identity_ids or not order:
        return result
    rank = {source_id: index for index, source_id in enumerate(order)}
    pairs: list[tuple[int, int]] = []
    if identity_ids:
        rows = (
            await db.execute(
                select(Account.identity_id, Account.source_id).where(
                    Account.identity_id.in_(identity_ids), Account.source_id.in_(order)
                )
            )
        ).all()
        pairs = [(int(identity_id), int(source_id)) for identity_id, source_id in rows]
    for identity_id, source_id in (extra or {}).items():
        pairs.append((int(identity_id), int(source_id)))
    for identity_id, source_id in pairs:
        if source_id not in rank:
            continue
        current = result.get(identity_id)
        if current is None or rank[source_id] < rank[current]:
            result[identity_id] = source_id
    return result


async def _identity_index(db: AsyncSession) -> dict[str, Identity]:
    """Username/email/display name → identity, used to resolve the manager reference."""
    rows = (await db.execute(select(Identity))).scalars().all()
    index: dict[str, Identity] = {}
    for identity in rows:
        for key in (identity.username, identity.email, identity.display_name):
            if key:
                index.setdefault(str(key).strip().lower(), identity)
    return index


def _resolve_manager(value: str, manager_index: dict[str, Identity]) -> Identity | None:
    """Resolve a manager reference (username, email, display name or LDAP DN) to an identity."""
    key = value.strip().lower()
    manager = manager_index.get(key)
    if manager is None and "=" in key:
        # ``uid=asmith,ou=people,dc=corp`` → ``asmith`` (the first RDN's value).
        _, _, rdn = key.partition("=")
        rdn = rdn.split(",", 1)[0].strip()
        if rdn:
            manager = manager_index.get(rdn)
    return manager


def apply_profile(
    identity: Identity,
    profile: IdentityProfile,
    record: Any,
    *,
    manager_index: dict[str, Identity],
) -> dict[str, Any]:
    """Apply one source's profile to an identity from a record. Returns the changed fields.

    Only mapped fields are written; an empty value at the top source **clears** the field (a
    missing value is not back-filled from a lower source). The manager is written only when
    the identity is not manager-locked.
    """
    changes: dict[str, Any] = {}
    identity.identity_profile_id = profile.id
    for mapping in profile.attribute_mappings or []:
        attribute = mapping.get("identity_attr")
        if not attribute or attribute == "username":
            continue
        if attribute == "lifecycle_state":
            _apply_lifecycle(identity, record, mapping, changes)
            continue
        if attribute not in MAPPED_IDENTITY_FIELDS:
            continue
        value = mapped_value(record, mapping)
        normalized = value if value else None
        if getattr(identity, attribute, None) != normalized:
            changes[attribute] = {"before": getattr(identity, attribute, None), "after": normalized}
            setattr(identity, attribute, normalized)
    mapped_attrs = {str(m.get("identity_attr")) for m in profile.attribute_mappings or []}
    if "display_name" not in mapped_attrs and {"first_name", "last_name"} <= mapped_attrs:
        composed = (
            " ".join(part for part in (identity.first_name, identity.last_name) if part) or None
        )
        if identity.display_name != composed:
            changes["display_name"] = {"before": identity.display_name, "after": composed}
            identity.display_name = composed
    if not identity.manager_locked:
        manager_value = scalar(getattr(record, "manager", None))
        if not manager_value:
            # The directory connectors leave the typed field empty; the profile's own
            # ``manager`` mapping names the raw attribute (a DN or uid) in ``attributes``.
            for mapping in profile.attribute_mappings or []:
                if mapping.get("identity_attr") == "manager":
                    manager_value = mapped_value(record, mapping)
                    break
        if manager_value:
            manager = _resolve_manager(manager_value, manager_index)
            if manager is not None and manager.id != identity.id:
                if identity.manager_identity_id != manager.id:
                    changes["manager_identity_id"] = {
                        "before": identity.manager_identity_id,
                        "after": manager.id,
                    }
                    identity.manager_identity_id = manager.id
            elif identity.manager_identity_id is not None:
                changes["manager_identity_id"] = {
                    "before": identity.manager_identity_id,
                    "after": None,
                }
                identity.manager_identity_id = None
        elif identity.manager_identity_id is not None:
            changes["manager_identity_id"] = {"before": identity.manager_identity_id, "after": None}
            identity.manager_identity_id = None
    return changes


def _apply_lifecycle(
    identity: Identity, record: Any, mapping: dict[str, Any], changes: dict[str, Any]
) -> None:
    """Write ``lifecycle_state`` / ``is_active`` from an HR employment status column.

    The mapping is ``{"identity_attr": "lifecycle_state", "source_attr": <column>}``; the
    transform is ignored (the status vocabulary is fixed by :func:`lifecycle_from_status`).
    """
    status = mapped_value(record, {**mapping, "transform": "none"})
    state, is_active = lifecycle_from_status(status)
    if not state:
        return
    if identity.lifecycle_state != state:
        changes["lifecycle_state"] = {"before": identity.lifecycle_state, "after": state}
        identity.lifecycle_state = state
    if identity.is_active != is_active:
        changes["is_active"] = {"before": identity.is_active, "after": is_active}
        identity.is_active = is_active


async def upsert_identities(
    db: AsyncSession,
    source: DataSource,
    profile: IdentityProfile,
    records: list[Any],
    identities: dict[str, Identity],
    result: Any,
) -> None:
    """Create/update identities from an authoritative source's records (precedence-aware).

    A record whose identity already answers to a **higher-precedence** authoritative source
    contributes its account but leaves the identity attributes alone. New identities take this
    source as their attribute source until a higher-precedence source claims them.
    """
    mappings = profile.attribute_mappings or []
    order = await current_order(db)
    resolved: list[tuple[Identity, Any]] = []
    for record in records:
        username = identity_key(mappings, record)
        if not username:
            continue
        key = username.strip().lower()
        identity = identities.get(key)
        if identity is None:
            identity = Identity(username=username, is_active=True, lifecycle_state="active")
            identities[key] = identity
            db.add(identity)
            if result is not None:
                result.identities_created += 1
        elif result is not None:
            result.identities_updated += 1
        resolved.append((identity, record))
    if not resolved:
        return
    await db.flush()
    # One query over the accounts of every authoritative source for the affected identities,
    # plus the pairs this sync is about to contribute.
    extra = {identity.id: source.id for identity, _ in resolved if identity.id is not None}
    top = await _top_source_with_account(
        db, [identity_id for identity_id in extra], order, extra=extra
    )
    winning = [pair for pair in resolved if top.get(pair[0].id) == source.id]
    if not winning:
        return
    manager_index = await _identity_index(db)
    for identity, _record in winning:
        identity.attribute_source_id = source.id
    # Apply values first so a manager reference by display name resolves against identities
    # this sync just created; then resolve managers in a second pass.
    for identity, record in winning:
        apply_profile(identity, profile, record, manager_index={})
    await db.flush()
    manager_index = await _identity_index(db)
    for identity, record in winning:
        apply_profile(identity, profile, record, manager_index=manager_index)
    await db.flush()


async def recompute_identities(
    db: AsyncSession,
    identity_ids: list[int] | None = None,
    *,
    log: bool = True,
) -> RecomputeResult:
    """Recompute attribute provenance and values from the **stored accounts**.

    No connector is called. For every identity the top authoritative source with an account
    wins; its profile is applied from the account's fields and ``attributes`` JSON. Identities
    whose winning source changed are recomputed; a repeated run is a no-op.
    """
    result = RecomputeResult()
    order = await current_order(db)
    profiles = await _profiles_by_source(db, order)
    query = select(Identity).order_by(Identity.id)
    if identity_ids is not None:
        if not identity_ids:
            return result
        query = query.where(Identity.id.in_(identity_ids))
    identities = list((await db.execute(query)).scalars().all())
    if not identities:
        return result
    top = await _top_source_with_account(db, [identity.id for identity in identities], order)
    manager_index = await _identity_index(db)
    for identity in identities:
        result.identities += 1
        winner = top.get(identity.id)
        before_source = identity.attribute_source_id
        if winner is None:
            # No authoritative account: provenance is cleared, values are kept until a source
            # claims the identity.
            if before_source is not None:
                identity.attribute_source_id = None
                result.attribute_source_changed += 1
            continue
        profile = profiles.get(winner)
        if profile is None:
            # Authoritative source without an identity profile: nothing to map, but it still
            # holds provenance so a lower source cannot write over it.
            if before_source != winner:
                identity.attribute_source_id = winner
                result.attribute_source_changed += 1
            continue
        record = await _winning_record(db, identity.id, winner)
        if record is None:
            continue
        if before_source != winner:
            identity.attribute_source_id = winner
            result.attribute_source_changed += 1
        changes = apply_profile(identity, profile, record, manager_index=manager_index)
        if "manager_identity_id" in changes:
            result.manager_changed += 1
        value_changes = {
            key: value for key, value in changes.items() if key != "manager_identity_id"
        }
        if value_changes:
            result.value_changes += len(value_changes)
            if len(result.changes) < 20:
                result.changes.append(
                    {
                        "identity_id": identity.id,
                        "username": identity.username,
                        "attribute_source_id": winner,
                        **value_changes,
                    }
                )
    await db.flush()
    if log and result.identities:
        logger.info(
            "Recomputed %d identities: %d provenance changes, %d manager changes",
            result.identities,
            result.attribute_source_changed,
            result.manager_changed,
        )
    return result


async def _winning_record(db: AsyncSession, identity_id: int, source_id: int) -> Any:
    """The account on the winning source, as an account-backed record."""
    account = await db.scalar(
        select(Account)
        .where(Account.identity_id == identity_id, Account.source_id == source_id)
        .order_by(Account.id)
        .limit(1)
    )
    if account is None:
        return None
    return AccountRecord.from_account(account)


_REPR_LIST = ("['", '["')


def _holds_list_repr(value: str | None) -> bool:
    """True for ``"['a', 'b']"`` (a Python list repr) but not for ``o['brien@x``."""
    if not value:
        return False
    text = value.strip()
    return text.startswith("[") and text.endswith("]") and any(m in text for m in _REPR_LIST)


def _unwrap_list_repr(value: str | None) -> str | None:
    """Recover the scalar a pre-0.8.1 column lost: the first element of the list repr.

    ``"['jdoe@corp.example.com']"`` → ``jdoe@corp.example.com``. Uses ``literal_eval`` (no
    code execution) and falls back to ``None`` when the text is not a well-formed list.
    """
    if not value:
        return None
    try:
        parsed = literal_eval(value.strip())
    except (ValueError, SyntaxError):
        return None
    if isinstance(parsed, (list, tuple)):
        return scalar(next((item for item in parsed if item not in (None, "")), None))
    return scalar(parsed)


async def repair_scalar_columns(db: AsyncSession) -> int:
    """Repair identities whose scalar columns hold a Python list repr (pre-0.8.1 upgrade).

    Earlier versions stored ``"['jdoe@corp.example.com']"`` when a profile mapped a column
    from a multi-valued directory attribute. Runs once on boot: only rows with such a value
    are recomputed (from their stored accounts, no connector call), so a clean install costs
    one query and a repaired one is idempotent. A value that merely *contains* ``['`` (an
    address such as ``o['brien@…``) is legitimate and left alone.
    """
    clauses = [
        getattr(Identity, field).like(f"%{marker}%")
        for field in MAPPED_IDENTITY_FIELDS
        for marker in _REPR_LIST
    ]
    rows = (await db.execute(select(Identity.id).where(or_(*clauses)).limit(1000))).scalars().all()
    if not rows:
        return 0
    candidates = (await db.execute(select(Identity).where(Identity.id.in_(rows)))).scalars().all()
    broken = [
        identity.id
        for identity in candidates
        if any(_holds_list_repr(getattr(identity, name)) for name in MAPPED_IDENTITY_FIELDS)
    ]
    if not broken:
        return 0
    result = await recompute_identities(db, broken, log=False)
    repaired = result.value_changes
    # Rows the recompute could not reach (no authoritative account with a profile) still
    # hold the real value inside the repr: unwrap it rather than discard the data.
    for identity in candidates:
        for name in MAPPED_IDENTITY_FIELDS:
            if _holds_list_repr(getattr(identity, name)):
                setattr(identity, name, _unwrap_list_repr(getattr(identity, name)))
                repaired += 1
    await db.commit()
    if repaired:
        logger.warning(
            "Repaired %d identity attribute value(s) on %d identit(y/ies) that held a list repr",
            repaired,
            len(broken),
        )
    return repaired


async def affected_by_new_order(
    db: AsyncSession, new_order: list[int], *, sample: int = 20
) -> dict[str, Any]:
    """Preview the impact of a new order **without writing** (the modal's live preview).

    Compares each identity's current attribute source with the winner under the new order,
    and counts the identities whose manager or values would change. Only a sample of the
    affected identities is returned. A manager change carries the ids and the names behind
    them (``before_name`` / ``after_name``, None when the manager is cleared).
    """
    current = await current_order(db)
    profiles = await _profiles_by_source(db, new_order)
    identities = list((await db.execute(select(Identity).order_by(Identity.id))).scalars().all())
    if not identities:
        return {
            "order": new_order,
            "attribute_source_changed": 0,
            "manager_changed": 0,
            "value_changes": 0,
            "identities_affected": 0,
            "sample": [],
            "unchanged": True,
        }
    top_new = await _top_source_with_account(
        db, [identity.id for identity in identities], new_order
    )
    top_old = await _top_source_with_account(db, [identity.id for identity in identities], current)
    manager_index = await _identity_index(db)
    # Several index keys can point at one identity; this map has one entry per identity.
    manager_names = {
        identity.id: identity.display_name or identity.username
        for identity in manager_index.values()
    }
    source_changed = 0
    manager_changed = 0
    value_changes = 0
    sample_rows: list[dict[str, Any]] = []
    for identity in identities:
        old_winner = top_old.get(identity.id)
        new_winner = top_new.get(identity.id)
        if new_winner == old_winner:
            continue
        source_changed += 1
        row: dict[str, Any] = {
            "identity_id": identity.id,
            "username": identity.username,
            "display_name": identity.display_name,
            "from_source_id": old_winner,
            "to_source_id": new_winner,
        }
        profile = profiles.get(new_winner) if new_winner is not None else None
        if profile is not None:
            record = await _winning_record(db, identity.id, new_winner)
            if record is not None:
                probe = Identity(
                    username=identity.username,
                    display_name=identity.display_name,
                    first_name=identity.first_name,
                    last_name=identity.last_name,
                    email=identity.email,
                    department=identity.department,
                    title=identity.title,
                    location=identity.location,
                    manager_identity_id=identity.manager_identity_id,
                    manager_locked=identity.manager_locked,
                )
                changes = apply_profile(probe, profile, record, manager_index=manager_index)
                if "manager_identity_id" in changes:
                    manager_changed += 1
                    change = changes["manager_identity_id"]
                    row["manager"] = {
                        **change,
                        "before_name": manager_names.get(change["before"]),
                        "after_name": manager_names.get(change["after"]),
                    }
                fields = {
                    key: value for key, value in changes.items() if key != "manager_identity_id"
                }
                value_changes += len(fields)
                if fields:
                    row["fields"] = sorted(fields)
        if len(sample_rows) < sample:
            sample_rows.append(row)
    return {
        "order": new_order,
        "attribute_source_changed": source_changed,
        "manager_changed": manager_changed,
        "value_changes": value_changes,
        "identities_affected": source_changed,
        "sample": sample_rows,
        "unchanged": source_changed == 0,
    }


async def identity_count(db: AsyncSession) -> int:
    return int(await db.scalar(select(func.count()).select_from(Identity)) or 0)


async def identities_using_source(db: AsyncSession, source_id: int) -> list[int]:
    rows = (
        (await db.execute(select(Identity.id).where(Identity.attribute_source_id == source_id)))
        .scalars()
        .all()
    )
    return [int(row) for row in rows]


async def identities_without_source(db: AsyncSession) -> list[int]:
    rows = (
        (await db.execute(select(Identity.id).where(Identity.attribute_source_id.is_(None))))
        .scalars()
        .all()
    )
    return [int(row) for row in rows]


async def accounts_by_source(db: AsyncSession, source_id: int) -> int:
    return int(
        await db.scalar(
            select(func.count()).select_from(Account).where(Account.source_id == source_id)
        )
        or 0
    )
