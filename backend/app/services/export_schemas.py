"""Verified export schemas: load shipped files and stage them as admin-editable rows.

Ships live in ``app/data/export_schemas/<vendor_code>.json`` — one verified user-access
export schema per Role Catalog vendor. The loader upserts them into the
``source_export_schemas`` table: shipped reference fields and the ``shipped`` column copy
follow the files on every load, while the staged ``columns`` copy is only rewritten while an
administrator has never edited it (``updated_by`` is null). That keeps *reset to verified*
exact and an edited tenant copy safe across data refreshes.

Written against the *sync* ORM ``Session`` (like the catalog loader) so the Alembic seed
migration and the application run the very same idempotent code.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.models.mixins import utcnow
from app.models.source_export_schema import SourceExportSchema
from app.schemas.export_schema import ExportColumnOut, ExportSchemaData, ExportSchemaOut

logger = logging.getLogger("simplified-iam.export_schemas")

DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "export_schemas"
EXPORT_SCHEMA_VERSION = "2027.01.02-1"


@dataclass
class LoadResult:
    """What one loader run changed."""

    created: int = 0
    updated: int = 0
    unchanged: int = 0


def schema_files(data_dir: Path = DATA_DIR) -> list[Path]:
    """Every shipped schema file, sorted by vendor code (a new vendor is a new file)."""
    return sorted(data_dir.glob("*.json"))


def load_schema_documents(data_dir: Path = DATA_DIR) -> list[ExportSchemaData]:
    """Read and validate every shipped file (a malformed file must fail loudly)."""
    documents: list[ExportSchemaData] = []
    for path in schema_files(data_dir):
        documents.append(
            ExportSchemaData.model_validate(json.loads(path.read_text(encoding="utf-8")))
        )
    return documents


def _columns_payload(document: ExportSchemaData) -> list[dict]:
    """The file's columns as plain JSON (what ``shipped`` stores and ``columns`` copies)."""
    return [column.model_dump(mode="json") for column in document.columns]


def load_export_schemas_sync(session: Session, data_dir: Path = DATA_DIR) -> LoadResult:
    """Validate and upsert every shipped schema file on a sync session. Idempotent."""
    result = LoadResult()
    documents = load_schema_documents(data_dir)
    for document in documents:
        row = session.get(SourceExportSchema, document.code)
        if row is None:
            row = SourceExportSchema(code=document.code)
            session.add(row)
            result.created += 1
        elif (
            row.export_name != document.export_name
            or row.shipped != _columns_payload(document)
            or row.reviewed_at != document.reviewed_at
        ):
            result.updated += 1
        else:
            result.unchanged += 1
        # Shipped reference fields follow the files; the tenant's staged columns do not
        # (they are rewritten only while untouched, below).
        row.vendor = document.vendor
        row.product = document.product
        row.export_name = document.export_name
        row.format = document.format
        row.delimiter = document.delimiter
        row.docs_url = document.docs_url
        row.reviewed_at = document.reviewed_at
        row.confidence = document.confidence
        row.notes = list(document.notes)
        row.sources = list(document.sources)
        row.shipped = _columns_payload(document)
        if row.updated_at is None:
            # First sight, or reset: the staged copy is the shipped copy.
            row.columns = [dict(column) for column in row.shipped]
        row.loaded_at = utcnow()
    session.flush()
    logger.info(
        "Export schemas loaded: %s staged (%s new, %s updated, %s unchanged)",
        len(documents),
        result.created,
        result.updated,
        result.unchanged,
    )
    return result


def _out(row: SourceExportSchema) -> ExportSchemaOut:
    return ExportSchemaOut(
        code=row.code,
        vendor=row.vendor,
        product=row.product,
        export_name=row.export_name,
        format=row.format,
        delimiter=row.delimiter,
        docs_url=row.docs_url,
        reviewed_at=row.reviewed_at,
        confidence=row.confidence,
        notes=list(row.notes or []),
        sources=list(row.sources or []),
        columns=[ExportColumnOut.model_validate(column) for column in row.columns or []],
        updated_by=row.updated_by,
        updated_at=row.updated_at,
        edited=row.updated_by is not None,
    )


async def list_schemas(db: AsyncSession) -> list[ExportSchemaOut]:
    """Every staged schema, vendors alphabetical (admin-only surface, presets-style)."""
    rows = (
        (await db.execute(select(SourceExportSchema).order_by(SourceExportSchema.vendor)))
        .scalars()
        .all()
    )
    return [_out(row) for row in rows]


async def get_schema(db: AsyncSession, code: str) -> ExportSchemaOut | None:
    """One staged schema, or None."""
    row = await db.get(SourceExportSchema, code)
    return _out(row) if row is not None else None


async def ensure_seeded(db: AsyncSession) -> LoadResult | None:
    """Seed staged rows on first access (databases created with create_all).

    The migration seeds explicitly; this covers any database that has the table but no rows.
    The seed commits itself because it runs inside read endpoints whose callers do not commit.
    """
    loaded = await db.scalar(select(func.count()).select_from(SourceExportSchema))
    if loaded:
        return None
    result = await db.run_sync(load_export_schemas_sync)
    await db.commit()
    return result


async def reload_schemas(db: AsyncSession) -> LoadResult:
    """Re-run the loader (admin action): refresh shipped data, keep tenant edits."""
    return await db.run_sync(load_export_schemas_sync)


async def update_columns(
    db: AsyncSession, code: str, columns: list[dict], *, actor: str
) -> ExportSchemaOut:
    """Replace the staged columns of one schema (names must match the staged set)."""
    row = await db.get(SourceExportSchema, code)
    if row is None:
        raise LookupError(code)
    staged_names = [str(column.get("name")) for column in row.columns or []]
    incoming_names = [str(column["name"]) for column in columns]
    if sorted(staged_names) != sorted(incoming_names):
        raise ValueError("column names must match the staged schema exactly")
    row.columns = [dict(column) for column in columns]
    row.updated_by = actor
    row.updated_at = utcnow()
    await db.flush()
    return _out(row)


async def reset_schema(db: AsyncSession, code: str) -> ExportSchemaOut:
    """Restore the staged columns from the shipped file copy (drop the tenant's edits)."""
    row = await db.get(SourceExportSchema, code)
    if row is None:
        raise LookupError(code)
    row.columns = [dict(column) for column in row.shipped or []]
    row.updated_by = None
    row.updated_at = None
    await db.flush()
    return _out(row)
