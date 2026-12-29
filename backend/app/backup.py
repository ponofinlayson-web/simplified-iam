"""Backup command: a consistent SQLite copy plus a manifest, or the exact ``pg_dump`` command.

Run inside the app container (``python -m app.backup create --out DIR``). For SQLite the copy is
``VACUUM INTO`` — a transactionally consistent snapshot taken while the app keeps serving — plus
any non-secret files in the data directory (source-file uploads are stored *in* the database, so
the VACUUM INTO already covers them). For Postgres the command prints the exact ``pg_dump`` to run
in the db container (``scripts/backup.sh`` orchestrates both cases).

The ``manifest.json`` (version, db kind, row counts) is written to the output directory **and** a
copy to the data directory so the readiness card can report the last-backup age. The secret key is
never written into a backup.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import shutil
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import text

from app.core.settings import get_settings
from app.core.version import get_version
from app.db import SessionLocal

_SECRET_FILENAME = "secret.key"
_MANIFEST_FILENAME = "manifest.json"

COUNT_TABLES = ("identities", "accounts", "data_sources", "users", "entitlements")


async def _counts(db) -> dict[str, int]:  # noqa: ANN001
    counts: dict[str, int] = {}
    for table in COUNT_TABLES:
        counts[table] = int(await db.scalar(text(f"SELECT COUNT(*) FROM {table}")) or 0)
    return counts


def _vacuum_into(source: Path, target: Path) -> None:
    """A consistent SQLite snapshot (``VACUUM INTO``) into ``target``."""
    connection = sqlite3.connect(str(source))
    try:
        quoted = str(target).replace("'", "''")
        connection.execute(f"VACUUM INTO '{quoted}'")
    finally:
        connection.close()


def _copy_data_dir(data_dir: Path, out_dir: Path) -> None:
    """Copy non-secret, non-DB files (e.g. future uploads) from the data directory."""
    target = out_dir / "data"
    target.mkdir(parents=True, exist_ok=True)
    for path in data_dir.iterdir():
        if not path.is_file() or path.name in {_SECRET_FILENAME, _MANIFEST_FILENAME}:
            continue
        if path.suffix == ".db":
            continue  # the VACUUM INTO copy is the authoritative database snapshot
        shutil.copy2(path, target / path.name)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_checksums(out_dir: Path) -> None:
    files = sorted(p for p in out_dir.rglob("*") if p.is_file() and p.name != "sha256sums.txt")
    lines = [f"{_sha256(p)}  {p.relative_to(out_dir)}" for p in files]
    (out_dir / "sha256sums.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _pg_dump_command(out_dir: Path) -> str:
    target = out_dir / "simplified-iam.dump"
    return (
        "sudo -n docker compose --profile postgres exec -T db "
        "pg_dump -U sia -d simplified_iam --clean --if-exists "
        f"> {target}"
    )


def _write_manifest(out_dir: Path, db_kind: str, counts: dict[str, int], timestamp: str) -> None:
    manifest = {
        "created_at": timestamp,
        "version": get_version(),
        "database": db_kind,
        "counts": counts,
    }
    payload = json.dumps(manifest, indent=2)
    (out_dir / _MANIFEST_FILENAME).write_text(payload, encoding="utf-8")
    data_dir = get_settings().data_dir
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / _MANIFEST_FILENAME).write_text(payload, encoding="utf-8")


async def create_backup(out_dir: Path) -> Path:
    """Create a backup under ``out_dir`` and return it."""
    settings = get_settings()
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out_dir.mkdir(parents=True, exist_ok=True)

    async with SessionLocal() as db:
        counts = await _counts(db)

    db_kind = "sqlite" if settings.database_url.startswith("sqlite") else "postgres"
    if db_kind == "sqlite":
        source = Path(settings.database_url.split("///", 1)[1])
        target = out_dir / f"simplified-iam-{timestamp}.db"
        _vacuum_into(source, target)
        _copy_data_dir(settings.data_dir, out_dir)
    else:
        print(_pg_dump_command(out_dir))

    _write_manifest(out_dir, db_kind, counts, timestamp)
    _write_checksums(out_dir)
    return out_dir


def main() -> None:
    parser = argparse.ArgumentParser(description="Create a Simplified-IAM backup.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    create_parser = subparsers.add_parser("create", help="create a backup")
    create_parser.add_argument("--out", required=True, help="output directory")
    args = parser.parse_args()
    asyncio.run(create_backup(Path(args.out)))


if __name__ == "__main__":
    main()
