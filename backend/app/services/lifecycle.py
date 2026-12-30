"""Lifecycle event derivation (Phase L): compare pre-sync state to post-sync state.

A sync-end hook snapshots the identities a source touches before ``apply_snapshot`` and again
after, then diffs the two into the five fixed event types (``joiner``, ``mover``, ``leaver``,
``access_granted``, ``access_removed``). Idempotency is per ``(identity, event, sync run)`` via a
sha1 ``dedupe_key``, so a re-run of the same sync never duplicates an event.

The leaver semantics are **not** re-derived here — they reuse Phase I's ``LEAVER_STATES`` and the
precedence ``lifecycle_from_status`` vocabulary (``leave`` is employed-on-leave, never a leaver).
"""

from __future__ import annotations

import hashlib
import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.models.account import Account, AccountEntitlement
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.models.lifecycle import LifecycleEvent
from app.models.mixins import utcnow
from app.models.source import DataSource
from app.models.sync import SyncRun
from app.services.catalog.queries import effective_entitlement_privileged
from app.services.risk.engine import LEAVER_STATES

logger = logging.getLogger("simplified-iam.lifecycle")

# Lifecycle states that are *not yet* an active employee with an account — a joiner event fires
# when one of these becomes active (with an account on the syncing source).
PREHIRE_STATES = ("prehire", None)

MOVER_FIELDS = ("department", "title", "location", "manager_identity_id")


def _dedupe_key(
    sync_run_id: int,
    event_type: str,
    identity_id: int,
    *,
    account_id: int | None = None,
    entitlement_id: int | None = None,
) -> str:
    raw = f"{sync_run_id}:{event_type}:{identity_id}:{account_id or 0}:{entitlement_id or 0}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:40]


async def capture_state(db: AsyncSession, source_id: int) -> dict[int, dict[str, Any]]:
    """Snapshot every identity with an account on ``source_id``.

    Each value carries the identity's lifecycle attributes, the access set
    ``{(account_id, entitlement_id)}`` and the effective privileged entitlement ids, so the
    access events can record the privileged flag and the leaver event can record held access.
    """
    rows = await db.execute(
        select(Account.id, Account.identity_id).where(
            Account.source_id == source_id, Account.identity_id.is_not(None)
        )
    )
    account_to_identity: dict[int, int] = {}
    identity_ids: set[int] = set()
    for account_id, identity_id in rows.all():
        account_to_identity[int(account_id)] = int(identity_id)
        identity_ids.add(int(identity_id))

    state: dict[int, dict[str, Any]] = {}
    if not identity_ids:
        return state

    identities = (
        (await db.execute(select(Identity).where(Identity.id.in_(list(identity_ids)))))
        .scalars()
        .all()
    )
    by_id = {identity.id: identity for identity in identities}
    for identity_id in identity_ids:
        identity = by_id.get(identity_id)
        if identity is None:
            continue
        state[identity_id] = {
            "identity_id": identity_id,
            "lifecycle_state": identity.lifecycle_state,
            "is_active": identity.is_active,
            "department": identity.department,
            "title": identity.title,
            "location": identity.location,
            "manager_identity_id": identity.manager_identity_id,
            "access": set(),
            "privileged_entitlements": set(),
            "entitlement_count": 0,
        }

    # The access set across the source's accounts (one query), then assign per identity.
    account_ids = list(account_to_identity)
    access_rows = await db.execute(
        select(AccountEntitlement.account_id, AccountEntitlement.entitlement_id).where(
            AccountEntitlement.account_id.in_(account_ids)
        )
    )
    all_entitlement_ids: set[int] = set()
    for account_id, entitlement_id in access_rows.all():
        identity_id = account_to_identity.get(int(account_id))
        if identity_id is None:
            continue
        all_entitlement_ids.add(int(entitlement_id))
        state[identity_id]["access"].add((int(account_id), int(entitlement_id)))

    if all_entitlement_ids:
        privileged_rows = await db.execute(
            select(Entitlement.id).where(
                Entitlement.id.in_(list(all_entitlement_ids)),
                effective_entitlement_privileged(),
            )
        )
        privileged_ids = {int(row[0]) for row in privileged_rows.all()}
        for identity_id in state:
            access = state[identity_id]["access"]
            state[identity_id]["privileged_entitlements"] = {
                entitlement_id for _, entitlement_id in access if entitlement_id in privileged_ids
            }
            state[identity_id]["entitlement_count"] = len(
                {entitlement_id for _, entitlement_id in access}
            )
    return state


async def _insert_event(
    db: AsyncSession,
    *,
    sync_run_id: int,
    source_id: int,
    event_type: str,
    identity_id: int,
    account_id: int | None,
    entitlement_id: int | None,
    details: dict[str, Any],
) -> bool:
    """Insert one event inside a savepoint; a unique-key collision is a no-op (returns False)."""
    event = LifecycleEvent(
        identity_id=identity_id,
        event_type=event_type,
        source_id=source_id,
        sync_run_id=sync_run_id,
        account_id=account_id,
        entitlement_id=entitlement_id,
        details=details,
        occurred_at=utcnow(),
        dedupe_key=_dedupe_key(
            sync_run_id,
            event_type,
            identity_id,
            account_id=account_id,
            entitlement_id=entitlement_id,
        ),
    )
    try:
        async with db.begin_nested():
            db.add(event)
            await db.flush()
    except IntegrityError:
        # A re-run of the same sync (or a concurrent writer) already recorded this event.
        return False
    return True


def _leaver(before: dict[str, Any], after: dict[str, Any]) -> bool:
    """Was active/on-leave before and is now a leaver (reusing Phase I ``LEAVER_STATES``)."""
    was_active = bool(before.get("is_active")) and before.get("lifecycle_state") in (
        "active",
        "leave",
    )
    is_leaver = after.get("lifecycle_state") in LEAVER_STATES or not after.get("is_active")
    return was_active and is_leaver


def _joiner(before: dict[str, Any] | None, after: dict[str, Any]) -> bool:
    """Newly created by this sync, or moved from prehire/None to active with an account."""
    return before is None or (
        before.get("lifecycle_state") in PREHIRE_STATES and after.get("lifecycle_state") == "active"
    )


def _mover_fields(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any] | None:
    """The changed mover fields, or None when nothing moved."""
    changed = [field for field in MOVER_FIELDS if before.get(field) != after.get(field)]
    if not changed:
        return None
    return {
        "changed": changed,
        "from": {field: before.get(field) for field in changed},
        "to": {field: after.get(field) for field in changed},
    }


async def derive_events(
    db: AsyncSession, source: DataSource, run: SyncRun, before: dict[int, dict[str, Any]]
) -> dict[str, int]:
    """Diff the post-sync state against ``before`` and insert the five event types.

    Returns counts by type. Idempotent per (identity, event, sync run): a second call for the
    same run inserts nothing.
    """
    after = await capture_state(db, source.id)
    counts: dict[str, int] = {
        event_type: 0
        for event_type in ("joiner", "mover", "leaver", "access_granted", "access_removed")
    }
    occurred = utcnow()

    all_ids = set(before) | set(after)
    for identity_id in all_ids:
        before_state = before.get(identity_id)
        after_state = after.get(identity_id)

        if after_state is not None and _joiner(before_state, after_state):
            if before_state is None:
                details = {"created": True, "lifecycle_state": after_state["lifecycle_state"]}
            else:
                details = {
                    "from_lifecycle_state": before_state["lifecycle_state"],
                    "to_lifecycle_state": after_state["lifecycle_state"],
                }
            if await _insert_event(
                db,
                sync_run_id=run.id,
                source_id=source.id,
                event_type="joiner",
                identity_id=identity_id,
                account_id=None,
                entitlement_id=None,
                details=details,
            ):
                counts["joiner"] += 1

        if before_state is not None and after_state is not None:
            mover = _mover_fields(before_state, after_state)
            if mover is not None and await _insert_event(
                db,
                sync_run_id=run.id,
                source_id=source.id,
                event_type="mover",
                identity_id=identity_id,
                account_id=None,
                entitlement_id=None,
                details=mover,
            ):
                counts["mover"] += 1

            if _leaver(before_state, after_state):
                held_privileged = bool(after_state["privileged_entitlements"])
                if await _insert_event(
                    db,
                    sync_run_id=run.id,
                    source_id=source.id,
                    event_type="leaver",
                    identity_id=identity_id,
                    account_id=None,
                    entitlement_id=None,
                    details={
                        "from_lifecycle_state": before_state["lifecycle_state"],
                        "to_lifecycle_state": after_state["lifecycle_state"],
                        "from_is_active": before_state["is_active"],
                        "to_is_active": after_state["is_active"],
                        "held_privileged": held_privileged,
                        "entitlement_count": after_state["entitlement_count"],
                    },
                ):
                    counts["leaver"] += 1

        # Access diffs apply to every identity, including a joiner (whose whole access set is
        # "granted") and an identity that lost every account (whose set is all "removed").
        before_access = before_state["access"] if before_state is not None else set()
        after_access = after_state["access"] if after_state is not None else set()
        granted_privileged = (
            after_state["privileged_entitlements"] if after_state is not None else set()
        )
        removed_privileged = (
            before_state["privileged_entitlements"] if before_state is not None else set()
        )
        for account_id, entitlement_id in after_access - before_access:
            if await _insert_event(
                db,
                sync_run_id=run.id,
                source_id=source.id,
                event_type="access_granted",
                identity_id=identity_id,
                account_id=account_id,
                entitlement_id=entitlement_id,
                details={"privileged": entitlement_id in granted_privileged},
            ):
                counts["access_granted"] += 1
        for account_id, entitlement_id in before_access - after_access:
            if await _insert_event(
                db,
                sync_run_id=run.id,
                source_id=source.id,
                event_type="access_removed",
                identity_id=identity_id,
                account_id=account_id,
                entitlement_id=entitlement_id,
                details={"privileged": entitlement_id in removed_privileged},
            ):
                counts["access_removed"] += 1

    total = sum(counts.values())
    if total:
        await append_audit(
            db,
            actor="system",
            action="lifecycle.events_derived",
            entity_type="sync_run",
            entity_id=run.id,
            details={
                "source_id": source.id,
                "sync_run_id": run.id,
                "counts_by_type": counts,
                "occurred_at": occurred.isoformat(),
            },
        )
    return counts
