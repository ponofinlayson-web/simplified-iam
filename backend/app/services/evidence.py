"""Phase P: the evidence package — file uploads, hashing, caps and download.

The bytes never touch the database: each upload is written once under ``SIA_MEDIA_DIR`` as
``evidence/<campaign_id>/<uuid>.<ext>`` and the DB row carries only metadata (path, size, MIME,
sha256). The sha256 is what the audit entry (``evidence.uploaded`` / ``evidence.deleted``)
records, so an auditor can match the row, the audit trail and the file on disk.

Guards (per the brief): a MIME whitelist — screenshots (png/jpeg/webp), video (mp4/webm) and
voice (wav/mp3/m4a) — plus a per-file cap (``SIA_MEDIA_MAX_FILE_MB``, default 200) and a
per-campaign total cap (``SIA_MEDIA_MAX_TOTAL_MB``, default 2048, summed over the campaign's
``evidence_items`` rows). A rejected upload answers 415 (unsupported media type) or 413 (over a
cap) before anything is written; the router audits ``evidence.quota_exceeded`` on every 413.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from pathlib import Path

from fastapi import UploadFile
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.settings import get_settings
from app.models.campaign_stages import EvidenceItem
from app.services.campaign_errors import CampaignError

# Whitelist (the brief's list): screenshots, video and voice — the artefacts a reviewer
# attaches to prove what they saw. Documents are deliberately out (rendering them is not P).
EVIDENCE_MIME_WHITELIST = frozenset(
    {
        # screenshots
        "image/png",
        "image/jpeg",
        "image/webp",
        # video
        "video/mp4",
        "video/webm",
        # voice
        "audio/wav",
        "audio/x-wav",
        "audio/mpeg",
        "audio/mp3",
        "audio/mp4",
        "audio/x-m4a",
    }
)

_BYTES_PER_MB = 1024 * 1024

_SAFE_EXT = re.compile(r"^[A-Za-z0-9]{1,10}$")

CHUNK = 1024 * 1024


def max_file_bytes() -> int:
    """The per-file cap in bytes (``SIA_MEDIA_MAX_FILE_MB``, default 200 MB)."""
    return max(1, get_settings().media_max_file_mb) * _BYTES_PER_MB


def max_total_bytes() -> int:
    """The per-campaign cap in bytes (``SIA_MEDIA_MAX_TOTAL_MB``, default 2048 MB)."""
    return max(1, get_settings().media_max_total_mb) * _BYTES_PER_MB


class EvidenceError(CampaignError):
    """Raised for evidence upload/download rule violations (mapped by the router)."""


async def campaign_bytes_used(db: AsyncSession, campaign_id: int) -> int:
    """Total bytes already stored for a campaign."""
    return int(
        await db.scalar(
            select(func.coalesce(func.sum(EvidenceItem.size_bytes), 0)).where(
                EvidenceItem.campaign_id == campaign_id
            )
        )
        or 0
    )


def _sanitize_filename(filename: str) -> str:
    """Strip anything that could escape the storage directory or confuse the header."""
    name = Path(filename or "evidence.bin").name
    name = name.replace("\\", "_").replace("/", "_").strip() or "evidence.bin"
    return name[:255]


def _ext_for(filename: str, mime: str) -> str:
    """A safe file extension: the original's if sane, else one derived from the MIME."""
    suffix = Path(filename).suffix.lstrip(".")
    if suffix and _SAFE_EXT.fullmatch(suffix):
        return suffix.lower()
    fallback = {
        "image/png": "png",
        "image/jpeg": "jpg",
        "image/webp": "webp",
        "video/mp4": "mp4",
        "video/webm": "webm",
        "audio/wav": "wav",
        "audio/x-wav": "wav",
        "audio/mpeg": "mp3",
        "audio/mp3": "mp3",
        "audio/mp4": "m4a",
        "audio/x-m4a": "m4a",
    }.get(mime, "bin")
    return fallback


def storage_dir(campaign_id: int) -> Path:
    """The on-disk directory for one campaign's evidence (under ``SIA_MEDIA_DIR``)."""
    return Path(get_settings().media_dir) / "evidence" / str(campaign_id)


async def store_evidence(
    db: AsyncSession,
    campaign_id: int,
    upload: UploadFile,
    *,
    uploaded_by: str,
    description: str | None = None,
) -> EvidenceItem:
    """Validate, hash, write and register one evidence file (caller commits + audits)."""
    mime = (upload.content_type or "application/octet-stream").split(";")[0].strip().lower()
    if mime not in EVIDENCE_MIME_WHITELIST:
        raise EvidenceError(415, f"Unsupported media type: {mime or 'unknown'}")

    filename = _sanitize_filename(upload.filename or "evidence.bin")
    digest = hashlib.sha256()
    size = 0
    chunks: list[bytes] = []
    while True:
        chunk = await upload.read(CHUNK)
        if not chunk:
            break
        size += len(chunk)
        if size > max_file_bytes():
            raise EvidenceError(
                413, f"File exceeds the {max_file_bytes() // _BYTES_PER_MB} MB per-file cap"
            )
        digest.update(chunk)
        chunks.append(chunk)

    used = await campaign_bytes_used(db, campaign_id)
    if used + size > max_total_bytes():
        raise EvidenceError(
            413,
            f"Campaign evidence exceeds the {max_total_bytes() // _BYTES_PER_MB} MB total cap",
        )
    if size == 0:
        raise EvidenceError(400, "Empty files are not accepted as evidence")

    directory = storage_dir(campaign_id)
    directory.mkdir(parents=True, exist_ok=True)
    storage_path = directory / f"{uuid.uuid4().hex}.{_ext_for(filename, mime)}"
    storage_path.write_bytes(b"".join(chunks))

    row = EvidenceItem(
        campaign_id=campaign_id,
        filename=filename,
        storage_path=str(storage_path),
        mime=mime,
        size_bytes=size,
        sha256=digest.hexdigest(),
        description=(description or "").strip() or None,
        uploaded_by=uploaded_by,
    )
    db.add(row)
    await db.flush()
    return row


def read_evidence(row: EvidenceItem) -> tuple[bytes, str]:
    """Load an evidence file's bytes for download; the storage path never leaves the server."""
    path = Path(row.storage_path)
    if not path.is_file():
        raise EvidenceError(404, "Evidence file is missing from storage")
    return path.read_bytes(), row.mime


async def delete_evidence(db: AsyncSession, row: EvidenceItem) -> None:
    """Remove the file and the row (caller commits + audits)."""
    path = Path(row.storage_path)
    if path.is_file():
        path.unlink()
    await db.delete(row)
    await db.flush()


__all__ = [
    "EVIDENCE_MIME_WHITELIST",
    "EvidenceError",
    "campaign_bytes_used",
    "delete_evidence",
    "max_file_bytes",
    "max_total_bytes",
    "read_evidence",
    "store_evidence",
]
