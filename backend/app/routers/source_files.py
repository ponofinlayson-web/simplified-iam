"""Source file endpoints: preview, upload, sync trigger, accounts, correlation."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    UploadFile,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.core.auth import AdminUser, ReadUser
from app.core.settings import get_settings
from app.db import get_db
from app.models.account import Account
from app.models.identity import Identity
from app.models.source import DataSource, SourceFile
from app.schemas.source import (
    AccountOut,
    PreviewOut,
    UncorrelatedAccount,
)
from app.services.connectors.delimited_file import detect_columns
from app.services.correlation import account_attr_value, parse_criteria
from app.services.sync_service import SyncError, preview_from_bytes, run_sync

router = APIRouter(prefix="/api/sources", tags=["sources"])

MAX_PREVIEW = 20


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    return (
        forwarded.split(",")[0].strip()
        if forwarded
        else (request.client.host if request.client else "unknown")
    )


def _validate_upload(file: UploadFile, content: bytes) -> None:
    settings = get_settings()
    if len(content) > settings.max_upload_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"File exceeds the {settings.max_upload_mb} MB upload limit",
        )
    name = (file.filename or "").lower()
    if not name.endswith((".csv", ".tsv", ".txt", ".xlsx")):
        raise HTTPException(
            status_code=415, detail="Only CSV, TSV, TXT and XLSX files are accepted"
        )
    if not content:
        raise HTTPException(status_code=422, detail="Uploaded file is empty")


async def _get_source(db: AsyncSession, source_id: int) -> DataSource:
    source = await db.get(DataSource, source_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Source not found")
    return source


@router.post("/detect-columns")
async def detect_source_columns(
    _: ReadUser,
    file: UploadFile = File(...),
) -> dict[str, Any]:
    """Detect columns from an uploaded file before a mapping exists (wizard step 2)."""
    content = await file.read()
    _validate_upload(file, content)
    try:
        return detect_columns(content, file.filename or "upload.csv", {})
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/{source_id}/preview", response_model=PreviewOut)
async def preview_source_file(
    source_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
    file: UploadFile = File(...),
) -> PreviewOut:
    """Parse an uploaded file against the source mapping and return a sample."""
    source = await _get_source(db, source_id)
    content = await file.read()
    _validate_upload(file, content)
    try:
        payload = await preview_from_bytes(
            content,
            file.filename or "upload.csv",
            source.connector_config,
            limit=MAX_PREVIEW,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return PreviewOut.model_validate(payload)


@router.post("/{source_id}/upload", status_code=202)
async def upload_source_file(
    source_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
    file: UploadFile = File(...),
) -> dict[str, Any]:
    """Store the uploaded snapshot (replacing the previous one) and start a sync."""
    source = await _get_source(db, source_id)
    content = await file.read()
    _validate_upload(file, content)
    for existing in (
        await db.execute(select(SourceFile).where(SourceFile.source_id == source.id))
    ).scalars():
        await db.delete(existing)
    await db.flush()
    stored = SourceFile(
        source_id=source.id,
        filename=file.filename or "upload.csv",
        content_type=file.content_type,
        size_bytes=len(content),
        content=content,
    )
    db.add(stored)
    await db.flush()
    await append_audit(
        db,
        actor=admin.username,
        action="source.upload",
        entity_type="source",
        entity_id=source.id,
        details={
            "filename": stored.filename,
            "size_bytes": stored.size_bytes,
            "content_type": stored.content_type,
        },
        ip_address=_client_ip(request),
    )
    await db.commit()
    try:
        run = await run_sync(
            db, source, trigger="upload", actor=admin.username, ip_address=_client_ip(request)
        )
    except SyncError as exc:
        await db.rollback()
        source = await _get_source(db, source_id)
        await db.refresh(source)
        runs, _ = await _latest_runs(db, source_id)
        latest = runs[0] if runs else None
        return {
            "source_id": source.id,
            "file": stored.filename,
            "run_id": latest.id if latest else None,
            "status": "failed",
            "error": str(exc),
        }
    return {
        "source_id": source.id,
        "file": stored.filename,
        "run_id": run.id,
        "status": run.status,
        "stats": run.stats,
    }


async def _latest_runs(db: AsyncSession, source_id: int) -> tuple[list[Any], int]:
    from app.services.sync_service import list_runs

    return await list_runs(db, source_id=source_id, limit=1)


@router.post("/{source_id}/sync", status_code=202)
async def sync_source(
    source_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> dict[str, Any]:
    """Re-run aggregation from the stored file."""
    source = await _get_source(db, source_id)
    try:
        run = await run_sync(
            db, source, trigger="manual", actor=admin.username, ip_address=_client_ip(request)
        )
    except SyncError as exc:
        await db.rollback()
        runs, _ = await _latest_runs(db, source_id)
        latest = runs[0] if runs else None
        return {
            "run_id": latest.id if latest else None,
            "status": "failed",
            "error": str(exc),
        }
    return {"run_id": run.id, "status": run.status, "stats": run.stats}


@router.get("/{source_id}/accounts", response_model=list[AccountOut])
async def source_accounts(
    source_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
    q: str | None = Query(default=None),
    is_active: bool | None = Query(default=None),
    limit: int = Query(default=25, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[AccountOut]:
    """List accounts aggregated from a source."""
    await _get_source(db, source_id)
    query = select(Account).where(Account.source_id == source_id)
    if q:
        query = query.where(
            (Account.account_name.ilike(f"%{q}%"))
            | (Account.email.ilike(f"%{q}%"))
            | (Account.native_id.ilike(f"%{q}%"))
        )
    if is_active is not None:
        query = query.where(Account.is_active.is_(is_active))
    rows = (
        (await db.execute(query.order_by(Account.native_id).limit(limit).offset(offset)))
        .scalars()
        .all()
    )
    return [
        AccountOut(
            id=row.id,
            source_id=row.source_id,
            native_id=row.native_id,
            account_name=row.account_name,
            display_name=row.display_name,
            email=row.email,
            is_active=row.is_active,
            is_orphan=row.is_orphan,
            identity_id=row.identity_id,
            last_seen_at=row.last_seen_at,
            entitlements=[entitlement.name for entitlement in row.entitlements],
        )
        for row in rows
    ]


@router.get("/{source_id}/uncorrelated", response_model=list[UncorrelatedAccount])
async def source_uncorrelated(
    source_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
    limit: int = Query(default=100, ge=1, le=500),
) -> list[UncorrelatedAccount]:
    """List accounts on a source that have no linked identity."""
    await _get_source(db, source_id)
    rows = (
        (
            await db.execute(
                select(Account)
                .where(Account.source_id == source_id, Account.identity_id.is_(None))
                .order_by(Account.id)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return [UncorrelatedAccount.model_validate(row) for row in rows]


@router.get("/{source_id}/correlation-preview")
async def correlation_preview(
    source_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> dict[str, Any]:
    """Estimate how many accounts would link with the current criteria."""
    source = await _get_source(db, source_id)

    accounts = (
        (await db.execute(select(Account).where(Account.source_id == source_id))).scalars().all()
    )
    identities = (await db.execute(select(Identity))).scalars().all()
    criteria = parse_criteria(source.correlation_config)
    linked = 0
    for account in accounts:
        for criterion in criteria:
            value = criterion.normalize(account_attr_value(account, criterion.account_attr))
            if value is None:
                continue
            if any(
                criterion.normalize(getattr(identity, criterion.identity_attr, None)) == value
                for identity in identities
            ):
                linked += 1
                break
    return {
        "total": len(accounts),
        "matched": linked,
        "unmatched": len(accounts) - linked,
        "criteria": source.correlation_config,
    }
