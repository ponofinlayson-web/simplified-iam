"""Verified export schemas: stage, edit and reset vendor export schemas (admin only).

Every vendor in the role catalog ships a verified user-access export schema (the CSV/XLSX/API
export an operator can pull from the vendor's admin console). This surface stages those
schemas for delimited-file sources and lets **administrators only** edit the staged copy:
column descriptions, which columns are entitlement columns (they load into Entitlements) and
which of those are privileged (privileged entitlements flow into certifications and risk).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.core.auth import AdminUser
from app.db import get_db
from app.schemas.export_schema import (
    ExportSchemaList,
    ExportSchemaOut,
    ExportSchemaUpdate,
)
from app.services.export_schemas import (
    ensure_seeded,
    list_schemas,
    reload_schemas,
    reset_schema,
    update_columns,
)

router = APIRouter(prefix="/api/sources", tags=["sources"])


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    return (
        forwarded.split(",")[0].strip()
        if forwarded
        else (request.client.host if request.client else "unknown")
    )


@router.get("/export-schemas", response_model=ExportSchemaList)
async def list_export_schemas(
    _: AdminUser, db: Annotated[AsyncSession, Depends(get_db)]
) -> ExportSchemaList:
    """List the staged export schemas, one per role-catalog vendor (admin only).

    Read-only, so no audit entry; the seed runs here so a fresh database stages on first
    access the same way the catalog does.
    """
    await ensure_seeded(db)
    items = await list_schemas(db)
    return ExportSchemaList(items=items, total=len(items))


@router.put("/export-schemas/{code}", response_model=ExportSchemaOut)
async def update_export_schema(
    code: str,
    payload: ExportSchemaUpdate,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: AdminUser,
) -> ExportSchemaOut:
    """Edit one staged schema's columns: descriptions, entitlement flags, privileged flags.

    Column names must match the staged schema exactly — this edits the annotations of a
    verified schema, not its shape. Administrators only; every write is audited.
    """
    columns = [column.model_dump(mode="json") for column in payload.columns]
    try:
        schema = await update_columns(db, code, columns, actor=user.username)
    except LookupError as error:
        raise HTTPException(status_code=404, detail="Export schema not found") from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    await db.commit()
    await append_audit(
        db,
        actor=user.username,
        action="source_export_schema.update",
        entity_type="source_export_schema",
        entity_id=code,
        details={
            "entitlement_columns": [
                column["name"] for column in columns if column["is_entitlement"]
            ],
            "privileged_columns": [column["name"] for column in columns if column["is_privileged"]],
        },
        ip_address=_client_ip(request),
    )
    await db.commit()
    return schema


@router.post("/export-schemas/{code}/reset", response_model=ExportSchemaOut)
async def reset_export_schema(
    code: str,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: AdminUser,
) -> ExportSchemaOut:
    """Restore one schema's staged columns from the shipped verified copy (admin only)."""
    try:
        schema = await reset_schema(db, code)
    except LookupError as error:
        raise HTTPException(status_code=404, detail="Export schema not found") from error
    await db.commit()
    await append_audit(
        db,
        actor=user.username,
        action="source_export_schema.reset",
        entity_type="source_export_schema",
        entity_id=code,
        details={},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return schema


@router.post("/export-schemas/reload")
async def reload_export_schemas(
    db: Annotated[AsyncSession, Depends(get_db)], user: AdminUser
) -> dict[str, int]:
    """Re-read the shipped files: refresh verified data, keep tenant edits (admin only)."""
    result = await reload_schemas(db)
    await db.commit()
    await append_audit(
        db,
        actor=user.username,
        action="source_export_schema.reload",
        entity_type="source_export_schema",
        entity_id=None,
        details={key: getattr(result, key) for key in ("created", "updated", "unchanged")},
    )
    await db.commit()
    return {key: getattr(result, key) for key in ("created", "updated", "unchanged")}
