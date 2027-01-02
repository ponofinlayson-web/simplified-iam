"""Audit export to syslog (RFC 5424) — a read-only walk over immutable audit ids (Phase Q).

The chain is never touched: a cursor in ``integration_state`` (``syslog.last_audit_id``) walks
``audit_entries`` by id and ships RFC 5424 lines to UDP or TCP. A failed batch leaves the cursor
where it is and retries on the next tick; UDP sends are fire-and-forget (the transport has no
acknowledgement to wait for), TCP failures are reported through the state row's ``last_error``.

Line format: ``<PRI>1 <RFC3339> <HOST> <APP> - <action> [sia@48596 hash="…" prev_hash="…"] msg``.
The structured data carries the chain hashes so a SIEM can verify chain continuity off-box.
Details are the already-redacted stored JSON.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import socket
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit import AuditEntry
from app.models.integrations import (
    SYSLOG_FACILITIES,
    SYSLOG_PROTOCOLS,
    IntegrationState,
    SyslogSettings,
)
from app.models.mixins import utcnow

logger = logging.getLogger("simplified-iam.syslog")

STATE_KEY = "syslog.last_audit_id"
SD_ENTERPRISE_ID = "48596"  # PEN placeholder for the sia@ structured-data id
# Warning-shaped actions: failures, quota breaches and anything that still needs action.
_WARNING_MARKERS = ("failed", "quota_exceeded", "still_present", "locked")
_NON_PRINTABLE = re.compile(r"[^\x20-\x7e]")


async def resolve_settings(db: AsyncSession) -> SyslogSettings:
    """The singleton settings row, created with defaults on first use."""
    row = await db.get(SyslogSettings, 1)
    if row is None:
        row = SyslogSettings(id=1)
        db.add(row)
        await db.flush()
    return row


def _severity(action: str) -> int:
    """4 = warning for failure-shaped actions, 5 = notice otherwise."""
    lowered = (action or "").lower()
    return 4 if any(marker in lowered for marker in _WARNING_MARKERS) else 5


def _rfc3339(value: Any) -> str:
    """RFC 5424 timestamp with milliseconds (naive UTC in, ``…Z`` out)."""
    if value is None:
        return utcnow().strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    return value.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _sd_escape(value: str) -> str:
    """Escape PARAM-VALUE per RFC 5424 (``\\``, ``"`` and ``]``)."""
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("]", "\\]")


def _msg_text(entry: AuditEntry) -> str:
    """One printable line of ``actor action entity …details``."""
    compact = json.dumps(entry.details or {}, separators=(",", ":"), default=str)
    compact = _NON_PRINTABLE.sub(".", compact)
    entity = f"{entry.entity_type}:{entry.entity_id}" if entry.entity_id else entry.entity_type
    text = f"{entry.actor} {entry.action} {entity}"
    if compact and compact != "{}":
        text += f" {compact[:512]}"
    return text


def format_line(entry: AuditEntry, settings: SyslogSettings) -> str:
    """One RFC 5424 line for one audit entry."""
    pri = int(settings.facility) * 8 + _severity(entry.action)
    host = socket.gethostname()[:255] or "localhost"
    sd = (
        f'[sia@{SD_ENTERPRISE_ID} hash="{_sd_escape(entry.hash)}" '
        f'prev_hash="{_sd_escape(entry.prev_hash)}"]'
    )
    msgid = _NON_PRINTABLE.sub(".", (entry.action or "-"))[:128] or "-"
    return (
        f"<{pri}>1 {_rfc3339(entry.created_at)} {host} {settings.app_name} - {msgid} {sd} "
        f"{_msg_text(entry)}"
    )


async def _send(settings: SyslogSettings, lines: list[str]) -> None:
    """Ship one batch. UDP: a datagram per line. TCP: one connection for the whole batch.

    Raises only for TCP failures (UDP has no failure signal worth waiting on).
    """
    if settings.protocol == "udp":
        loop = asyncio.get_running_loop()
        for line in lines:
            await loop.run_in_executor(None, _udp_sendto, settings, line)
        return
    reader, writer = await asyncio.open_connection(settings.host or "", int(settings.port))
    try:
        writer.write(("\n".join(lines) + "\n").encode("utf-8"))
        await writer.drain()
    finally:
        writer.close()
        # Close errors must not mask a successful send.
        with contextlib.suppress(Exception):
            await writer.wait_closed()
        del reader


def _udp_sendto(settings: SyslogSettings, line: str) -> None:
    """Blocking UDP sendto, run in an executor (datagrams are fire-and-forget)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.sendto(line.encode("utf-8"), (settings.host or "", int(settings.port)))


async def syslog_cursor(db: AsyncSession) -> int:
    row = await db.get(IntegrationState, STATE_KEY)
    if row is None:
        return 0
    return int((row.value or {}).get("last_audit_id") or 0)


async def _set_cursor(db: AsyncSession, last_id: int, error: str | None = None) -> None:
    row = await db.get(IntegrationState, STATE_KEY)
    if row is None:
        row = IntegrationState(key=STATE_KEY, value={})
        db.add(row)
    row.value = {"last_audit_id": last_id, "last_error": error, "updated_at": utcnow().isoformat()}
    await db.flush()


async def export_batch(db: AsyncSession, *, limit: int | None = None) -> dict[str, Any]:
    """Export up to ``limit`` new audit entries. Commits; safe from the scheduler."""
    settings = await resolve_settings(db)
    if not settings.enabled or not settings.host:
        return {"sent": 0, "cursor": await syslog_cursor(db), "skipped": "disabled"}
    batch_limit = int(limit or settings.max_batch or 100)
    cursor = await syslog_cursor(db)
    entries = (
        (
            await db.execute(
                select(AuditEntry)
                .where(AuditEntry.id > cursor)
                .order_by(AuditEntry.id.asc())
                .limit(batch_limit)
            )
        )
        .scalars()
        .all()
    )
    if not entries:
        return {"sent": 0, "cursor": cursor}
    lines = [format_line(entry, settings) for entry in entries]
    error: str | None = None
    try:
        await _send(settings, lines)
    except Exception as exc:  # noqa: BLE001 - the cursor must survive a failed batch
        error = str(exc) or exc.__class__.__name__
        logger.warning("syslog export failed: %s", error)
    if error is None:
        # The batch went out: advance the cursor (UDP has no ack to wait for).
        await _set_cursor(db, int(entries[-1].id), None)
        await db.commit()
        return {"sent": len(lines), "cursor": int(entries[-1].id)}
    # A failed batch keeps its cursor and records the error for the settings UI.
    await _set_cursor(db, cursor, error)
    await db.commit()
    return {"sent": 0, "cursor": cursor, "error": error}


async def test_syslog(db: AsyncSession, settings: SyslogSettings) -> tuple[bool, str | None]:
    """Ship the newest audit entry (or a synthetic line) and report the transport result."""
    entry = (
        await db.execute(select(AuditEntry).order_by(AuditEntry.id.desc()).limit(1))
    ).scalar_one_or_none()
    line = (
        format_line(entry, settings)
        if entry is not None
        else (
            f"<{int(settings.facility) * 8 + 5}>1 {_rfc3339(None)} {socket.gethostname()} "
            f'{settings.app_name} - syslog.tested [sia@{SD_ENTERPRISE_ID} hash="{"0" * 64}" '
            f'prev_hash="{"0" * 64}"] syslog test'
        )
    )
    try:
        await _send(settings, [line])
        return True, None
    except Exception as exc:  # noqa: BLE001 - transport failures are the report
        return False, str(exc) or exc.__class__.__name__


def validate_settings(*, protocol: str, facility: int) -> str | None:
    """Return an error string for invalid protocol/facility, else None."""
    if protocol not in SYSLOG_PROTOCOLS:
        return f"protocol must be one of {', '.join(SYSLOG_PROTOCOLS)}"
    if facility not in SYSLOG_FACILITIES:
        facilities = ", ".join(str(f) for f in SYSLOG_FACILITIES)
        return f"facility must be one of {facilities} (local0..local7)"
    return None
