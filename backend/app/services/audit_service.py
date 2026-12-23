"""Audit service: append-only hash chain, verification and export."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit import AuditEntry

GENESIS_HASH = "0" * 64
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
    """Append a chained audit entry within the caller's transaction."""
    last = await db.scalar(select(AuditEntry).order_by(AuditEntry.id.desc()).limit(1))
    prev_hash = last.hash if last and last.hash else GENESIS_HASH
    entry = AuditEntry(
        actor=actor or "system",
        action=action,
        entity_type=entity_type,
        entity_id="" if entity_id is None else str(entity_id),
        details=redact(details or {}),
        ip_address=ip_address,
        prev_hash=prev_hash,
    )
    async with db.begin_nested():
        db.add(entry)
        await db.flush()
    entry.hash = compute_hash(prev_hash, entry_payload(entry))
    await db.flush()
    return entry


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
