"""Audit service: append-only hash chain, verification and export."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from typing import Any

from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit import GENESIS_HASH, AuditChainHead, AuditEntry
from app.models.mixins import utcnow

REDACTED_KEYS = {
    "password",
    "password_hash",
    "secret",
    "connector_secret",
    "client_secret",
    "token",
    "api_key",
    "authorization",
}

# Bounded retry when another writer wins the chain head. Five attempts is far more than a
# realistic contention window needs; exhausting them raises rather than silently breaking the
# chain, because a lost audit entry is better than a corrupt one.
MAX_HEAD_ATTEMPTS = 5


def canonical_json(payload: Any) -> str:
    """Serialize deterministically (sorted keys, no whitespace) for hashing."""
    return json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
    )


def compute_hash(prev_hash: str, entry: dict[str, Any]) -> str:
    """SHA-256 over the previous hash plus the canonical entry payload."""
    return hashlib.sha256((prev_hash + canonical_json(entry)).encode()).hexdigest()


def redact(details: dict[str, Any]) -> dict[str, Any]:
    """Mask secret-shaped keys from audit details."""
    out: dict[str, Any] = {}
    for key, value in (details or {}).items():
        if any(marker in key.lower() for marker in REDACTED_KEYS):
            out[key] = "***"
        elif isinstance(value, dict):
            out[key] = redact(value)
        else:
            out[key] = value
    return out


def entry_payload(entry: AuditEntry) -> dict[str, Any]:
    """Fields covered by the hash chain."""
    return {
        "id": entry.id,
        "actor": entry.actor,
        "action": entry.action,
        "entity_type": entry.entity_type,
        "entity_id": entry.entity_id,
        "details": entry.details,
        "created_at": entry.created_at.isoformat() if entry.created_at else None,
    }


async def _claim_head(db: AsyncSession, expected: str, new_hash: str) -> bool:
    """Atomically advance the chain head from ``expected`` to ``new_hash``.

    Returns True when this caller won the predecessor. Zero rows updated means another writer
    committed first; the caller re-reads and retries.
    """
    result = await db.execute(
        update(AuditChainHead)
        .where(AuditChainHead.id == 1, AuditChainHead.head_hash == expected)
        .values(head_hash=new_hash)
    )
    return result.rowcount == 1


async def _ensure_head_row(db: AsyncSession) -> None:
    """Create the head singleton on databases that predate the migration.

    Seeded from the existing chain tail, exactly like migration 0003, so a database that has
    audit rows but no head row verifies instead of restarting from GENESIS.
    """
    exists = await db.scalar(select(AuditChainHead.id).where(AuditChainHead.id == 1))
    if exists is not None:
        return
    tail = await db.scalar(select(AuditEntry.hash).order_by(AuditEntry.id.desc()).limit(1))
    try:
        async with db.begin_nested():
            db.add(AuditChainHead(id=1, head_hash=tail or GENESIS_HASH))
            await db.flush()
    except IntegrityError:
        # Another writer seeded the singleton first.
        pass


async def _head_and_next_id(db: AsyncSession) -> tuple[str, int]:
    """Read the chain head and the next row id.

    Two statements, not one: the head is a singleton and ``max(audit_entries.id)`` is an
    aggregate over a different table, so combining them yields a cartesian product. A stale
    ``next_id`` is harmless — the CAS on the head rejects a writer whose reads were overtaken,
    and the retry recomputes both.
    """
    await _ensure_head_row(db)
    head = await db.scalar(select(AuditChainHead.head_hash).where(AuditChainHead.id == 1))
    last_id = await db.scalar(select(func.max(AuditEntry.id))) or 0
    return str(head or GENESIS_HASH), int(last_id) + 1


async def _sync_sequence(db: AsyncSession, used_id: int) -> None:
    """Keep the identity sequence ahead of explicit ids on PostgreSQL.

    Every append inserts an explicit id (the hash covers it), which does not advance the
    sequence. Bumping it keeps a later plain INSERT working instead of colliding.
    """
    if db.bind is None or db.bind.dialect.name != "postgresql":
        return
    await db.execute(
        text("SELECT setval(pg_get_serial_sequence('audit_entries', 'id'), :used, true)"),
        {"used": used_id},
    )


async def append_audit(
    db: AsyncSession,
    *,
    actor: str,
    action: str,
    entity_type: str,
    entity_id: int | str | None = None,
    details: dict[str, Any] | None = None,
    ip_address: str | None = None,
) -> AuditEntry:
    """Append a chained audit entry within the caller's transaction.

    The chain head is claimed with a compare-and-swap *before* the entry is inserted, so row
    order keeps following chain order and the claim commits (or rolls back) with the caller.
    A losing writer never inserts, so contention leaves no gaps in the audit table.
    """
    payload_details = redact(details or {})
    last_error: RuntimeError | None = None
    for _ in range(MAX_HEAD_ATTEMPTS):
        prev_hash, next_id = await _head_and_next_id(db)
        entry = AuditEntry(
            id=next_id,
            actor=actor or "system",
            action=action,
            entity_type=entity_type,
            entity_id="" if entity_id is None else str(entity_id),
            details=payload_details,
            ip_address=ip_address,
            # Set explicitly: the hash is computed before the insert, so the column default
            # has not run yet and verify_chain must see the same value.
            created_at=utcnow(),
            prev_hash=prev_hash,
        )
        entry.hash = compute_hash(prev_hash, entry_payload(entry))
        if not await _claim_head(db, prev_hash, entry.hash):
            # Another writer won this predecessor: re-read the head and recompute.
            last_error = RuntimeError("Audit chain head is contended")
            continue
        async with db.begin_nested():
            db.add(entry)
            await db.flush()
        await _sync_sequence(db, next_id)
        # Phase Q emission hook (additive): queue webhook deliveries for this entry inside the
        # caller's transaction, so a rolled-back write never emits. The hook swallows its own
        # failures — the chain code above is untouched and an enqueue problem must never be able
        # to roll back an already-claimed audit entry.
        from app.services.webhooks import enqueue_audit_event

        await enqueue_audit_event(db, entry)
        return entry
    raise last_error or RuntimeError("Audit chain head is contended")


async def verify_chain(db: AsyncSession) -> dict[str, Any]:
    """Walk the chain; report the first row whose recorded hash does not match."""
    rows = (await db.execute(select(AuditEntry).order_by(AuditEntry.id.asc()))).scalars().all()
    prev = GENESIS_HASH
    checked = 0
    for row in rows:
        expected = compute_hash(prev, entry_payload(row))
        if row.prev_hash != prev or row.hash != expected:
            return {"ok": False, "checked": checked, "first_bad_id": row.id}
        prev = row.hash
        checked += 1
    return {"ok": True, "checked": checked, "first_bad_id": None}


def to_csv(rows: list[AuditEntry]) -> str:
    """Render audit rows as CSV text."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        ["id", "created_at", "actor", "action", "entity_type", "entity_id", "details", "hash"]
    )
    for row in rows:
        writer.writerow(
            [
                row.id,
                row.created_at.isoformat() if row.created_at else "",
                row.actor,
                row.action,
                row.entity_type,
                row.entity_id,
                canonical_json(row.details or {}),
                row.hash,
            ]
        )
    return buffer.getvalue()
