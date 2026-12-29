"""Source lifecycle endpoints: CRUD, test, upload, preview, sync trigger."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.core.auth import AdminUser, ReadUser
from app.core.settings import get_settings
from app.db import get_db
from app.models.account import Account
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.models.identity_profile import IdentityProfile
from app.models.source import DataSource
from app.schemas.source import (
    CorrelationCriterion,
    EntraConfig,
    LDAPConfig,
    PreviewRecord,
    SourceCreate,
    SourceList,
    SourceOut,
    SourceUpdate,
    WebApiPreviewOut,
    WebApiPreviewRequest,
)
from app.services.connectors import ConnectorError, test_connection, validate_config
from app.services.connectors import web_api as web_api_connector
from app.services.delta_state import clear_delta_state, get_delta_state, state_summary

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


async def _counts(db: AsyncSession, source_id: int) -> tuple[int, int]:
    accounts = await db.scalar(
        select(func.count()).select_from(Account).where(Account.source_id == source_id)
    )
    entitlements = await db.scalar(
        select(func.count()).select_from(Entitlement).where(Entitlement.source_id == source_id)
    )
    return int(accounts or 0), int(entitlements or 0)


async def _profile_id(db: AsyncSession, source_id: int) -> int | None:
    return await db.scalar(select(IdentityProfile.id).where(IdentityProfile.source_id == source_id))


async def _identity_ref(db: AsyncSession, identity_id: int | None) -> tuple[str | None, str | None]:
    """Label + email for an owner/technician identity (shown in the source Settings tab)."""
    if not identity_id:
        return None, None
    identity = await db.get(Identity, identity_id)
    if identity is None:
        return None, None
    return (identity.display_name or identity.username), identity.email


async def to_out(db: AsyncSession, source: DataSource) -> SourceOut:
    """Serialize a source with counts (never exposes the connector secret)."""
    accounts, entitlements = await _counts(db, source.id)
    owner_name, owner_email = await _identity_ref(db, source.owner_identity_id)
    technician_name, technician_email = await _identity_ref(db, source.technician_identity_id)
    return SourceOut(
        id=source.id,
        name=source.name,
        description=source.description,
        source_type=source.source_type,
        owner_identity_id=source.owner_identity_id,
        technician_identity_id=source.technician_identity_id,
        technician_name=technician_name,
        technician_email=technician_email,
        owner_name=owner_name,
        owner_email=owner_email,
        is_authoritative=source.is_authoritative,
        is_active=source.is_active,
        connector_config=dict(source.connector_config or {}),
        account_schema=list(source.account_schema or []),
        correlation_config=list(source.correlation_config or []),
        sync_interval_minutes=source.sync_interval_minutes,
        next_sync_at=source.next_sync_at,
        last_sync_at=source.last_sync_at,
        delete_guard_percent=source.delete_guard_percent,
        has_secret=bool(source.connector_secret),
        created_at=source.created_at,
        updated_at=source.updated_at,
        account_count=accounts,
        entitlement_count=entitlements,
        identity_profile_id=await _profile_id(db, source.id),
    )


async def _get_source(db: AsyncSession, source_id: int) -> DataSource:
    source = await db.get(DataSource, source_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Source not found")
    return source


async def _ensure_profile(
    db: AsyncSession,
    source: DataSource,
    mappings: list[dict[str, Any]] | None = None,
) -> IdentityProfile:
    """Create the identity profile that backs an authoritative source."""
    profile = await db.scalar(select(IdentityProfile).where(IdentityProfile.source_id == source.id))
    if profile is None:
        profile = IdentityProfile(
            name=f"{source.name} profile",
            source_id=source.id,
            priority=10,
            attribute_mappings=mappings or default_identity_mappings(source.connector_config),
        )
        db.add(profile)
        await db.flush()
    return profile


def default_identity_mappings(connector_config: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Derive identity attribute mappings from a delimited-file connector config."""
    mapping = (connector_config or {}).get("mapping") or {}
    candidates: list[tuple[str, str]] = [
        ("username", "email"),
        ("email", "email"),
        ("display_name", "display_name"),
        ("first_name", "first_name"),
        ("last_name", "last_name"),
        ("department", "department"),
        ("title", "title"),
        ("location", "location"),
        ("manager", "manager"),
    ]
    mappings: list[dict[str, Any]] = []
    seen_identity_attrs: set[str] = set()
    for identity_attr, source_attr in candidates:
        column = mapping.get(source_attr)
        if not column or identity_attr in seen_identity_attrs:
            continue
        seen_identity_attrs.add(identity_attr)
        mappings.append(
            {
                "identity_attr": identity_attr,
                "source_attr": column,
                "transform": "lower" if identity_attr in ("username", "email") else "none",
            }
        )
    return mappings


@router.get("", response_model=SourceList)
async def list_sources(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
    source_type: str | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> SourceList:
    """List sources with account/entitlement counts."""
    query = select(DataSource)
    if source_type:
        query = query.where(DataSource.source_type == source_type)
    if q:
        query = query.where(DataSource.name.ilike(f"%{q}%"))
    total = int(await db.scalar(select(func.count()).select_from(query.subquery())) or 0)
    rows = (
        (await db.execute(query.order_by(DataSource.id).limit(limit).offset(offset)))
        .scalars()
        .all()
    )
    return SourceList(items=[await to_out(db, row) for row in rows], total=total)


@router.post("", response_model=SourceOut, status_code=201)
async def create_source(
    payload: SourceCreate,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> SourceOut:
    """Create a source after validating its connector configuration."""
    try:
        validate_config(payload.source_type, payload.connector_config)
    except ConnectorError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if await db.scalar(select(DataSource.id).where(DataSource.name == payload.name)):
        raise HTTPException(status_code=409, detail="A source with this name already exists")
    source = DataSource(
        name=payload.name,
        description=payload.description,
        source_type=payload.source_type,
        owner_identity_id=payload.owner_identity_id,
        technician_identity_id=payload.technician_identity_id,
        is_authoritative=payload.is_authoritative,
        is_active=payload.is_active,
        connector_config=payload.connector_config,
        connector_secret=payload.connector_secret,
        account_schema=[attribute.model_dump() for attribute in payload.account_schema],
        correlation_config=[criterion.model_dump() for criterion in payload.correlation_config],
        sync_interval_minutes=payload.sync_interval_minutes,
        delete_guard_percent=payload.delete_guard_percent,
    )
    db.add(source)
    await db.flush()
    if source.is_authoritative:
        await _ensure_profile(db, source)
    from app.services.precedence import normalize_after_source_change

    await normalize_after_source_change(db, source_id=source.id, actor=admin.username)
    await append_audit(
        db,
        actor=admin.username,
        action="source.create",
        entity_type="source",
        entity_id=source.id,
        details={"name": source.name, "source_type": source.source_type},
        ip_address=_client_ip(request),
    )
    await db.commit()
    await db.refresh(source)
    return await to_out(db, source)


@router.get("/{source_id}", response_model=SourceOut)
async def get_source(
    source_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> SourceOut:
    """Return one source."""
    return await to_out(db, await _get_source(db, source_id))


@router.put("/{source_id}", response_model=SourceOut)
async def update_source(
    source_id: int,
    payload: SourceUpdate,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> SourceOut:
    """Update a source; connector config is re-validated when present."""
    source = await _get_source(db, source_id)
    changes: dict[str, Any] = {}
    data = payload.model_dump(exclude_unset=True)
    if "connector_config" in data and data["connector_config"] is not None:
        try:
            validate_config(data.get("source_type") or source.source_type, data["connector_config"])
        except ConnectorError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    for field in (
        "name",
        "description",
        "is_active",
        "sync_interval_minutes",
        "delete_guard_percent",
    ):
        if field in data and data[field] is not None:
            setattr(source, field, data[field])
            changes[field] = data[field]
    # These two are nullable on purpose: an explicit ``null`` removes the owner / technician
    # (the route then falls through to the next role). ``exclude_unset`` keeps "not sent" apart.
    for field in ("owner_identity_id", "technician_identity_id"):
        if field in data:
            setattr(source, field, data[field])
            changes[field] = data[field]
    if "connector_config" in data and data["connector_config"] is not None:
        source.connector_config = data["connector_config"]
        changes["connector_config"] = "***"
    if "connector_secret" in data and data["connector_secret"]:
        source.connector_secret = data["connector_secret"]
        changes["connector_secret"] = "***"
    # Phase O2: a config/secret edit can change what the directory returns, so the stored
    # delta link / watermark is no longer valid — the next run is a full snapshot.
    if source.source_type in ("ldap", "entra") and (
        "connector_config" in changes or "connector_secret" in changes
    ):
        await clear_delta_state(db, source.id)
        changes["delta_state"] = "reset"
    if "correlation_config" in data and data["correlation_config"] is not None:
        source.correlation_config = [
            CorrelationCriterion.model_validate(item).model_dump()
            for item in data["correlation_config"]
        ]
        changes["correlation_config"] = source.correlation_config
    if "account_schema" in data and data["account_schema"] is not None:
        source.account_schema = data["account_schema"]
        changes["account_schema"] = source.account_schema
    if "is_authoritative" in data and data["is_authoritative"] is not None:
        source.is_authoritative = bool(data["is_authoritative"])
        changes["is_authoritative"] = source.is_authoritative
        if source.is_authoritative:
            await _ensure_profile(db, source)
    if "is_authoritative" in changes or "technician_identity_id" in changes:
        from app.services.precedence import normalize_after_source_change

        await normalize_after_source_change(db, source_id=source.id, actor=admin.username)
    await append_audit(
        db,
        actor=admin.username,
        action="source.update",
        entity_type="source",
        entity_id=source.id,
        details={"name": source.name, "changes": sorted(changes)},
        ip_address=_client_ip(request),
    )
    await db.commit()
    await db.refresh(source)
    return await to_out(db, source)


def _delta_enabled(source: DataSource) -> bool:
    if source.source_type == "ldap":
        return LDAPConfig.model_validate(source.connector_config or {}).delta_enabled
    if source.source_type == "entra":
        return EntraConfig.model_validate(source.connector_config or {}).delta_enabled
    return False


@router.get("/{source_id}/delta")
async def get_source_delta(
    source_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _user: ReadUser,
) -> dict[str, Any]:
    """Read a source's delta aggregation state (no raw token / cookie is returned)."""
    source = await _get_source(db, source_id)
    state = await get_delta_state(db, source.id)
    summary = state_summary(state, delta_enabled=_delta_enabled(source))
    return {"source_id": source.id, "source_type": source.source_type, **summary}


@router.post("/{source_id}/delta/reset")
async def reset_source_delta(
    source_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> dict[str, Any]:
    """Force a full sync on the next run by clearing the stored delta state."""
    source = await _get_source(db, source_id)
    await clear_delta_state(db, source.id)
    await append_audit(
        db,
        actor=admin.username,
        action="source.delta_reset",
        entity_type="source",
        entity_id=source.id,
        details={"source_name": source.name, "reason": "force full sync"},
        ip_address=_client_ip(request),
    )
    await db.commit()
    state = await get_delta_state(db, source.id)
    summary = state_summary(state, delta_enabled=_delta_enabled(source))
    return {"source_id": source.id, "source_type": source.source_type, **summary}


@router.delete("/{source_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_source(
    source_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> None:
    """Delete a source and all of its aggregated data."""
    source = await _get_source(db, source_id)
    await append_audit(
        db,
        actor=admin.username,
        action="source.delete",
        entity_type="source",
        entity_id=source.id,
        details={"name": source.name},
        ip_address=_client_ip(request),
    )
    await db.delete(source)
    await db.flush()
    from app.services.precedence import normalize_after_source_change

    await normalize_after_source_change(db, source_id=source.id, actor=admin.username)
    await db.commit()


@router.post("/{source_id}/test")
async def test_source(
    source_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> dict[str, Any]:
    """Validate the stored configuration for a source (uses the stored secret)."""
    source = await _get_source(db, source_id)
    try:
        result = await test_connection(
            source.source_type, source.connector_config, source.connector_secret
        )
    except ConnectorError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return result


@router.post("/validate-config")
async def validate_source_config(
    payload: dict[str, Any],
    _: ReadUser,
) -> dict[str, Any]:
    """Validate a connector configuration without saving it (wizard test step)."""
    source_type = str(payload.get("source_type", "delimited_file"))
    config = payload.get("connector_config") or payload.get("config") or {}
    secret = payload.get("connector_secret") or None
    try:
        result = await test_connection(source_type, config, secret)
    except ConnectorError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return result


@router.post("/web-api/preview", response_model=WebApiPreviewOut)
async def preview_web_api(
    payload: WebApiPreviewRequest,
    _: AdminUser,
) -> WebApiPreviewOut:
    """Fetch page 1 of a Web API source and return the mapped sample rows.

    Works before the source exists, so the wizard can show exactly what a sync would
    aggregate. The secret is used for this request only and is never echoed back.
    """
    try:
        result = await web_api_connector.preview(payload.connector_config, payload.connector_secret)
    except ValueError as exc:  # pydantic validation of the connector config
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return WebApiPreviewOut(
        ok=result.ok,
        status_code=result.status_code,
        latency_ms=result.latency_ms,
        message=result.message,
        sample_count=result.sample_count,
        total_seen=result.total_seen,
        skipped=result.skipped,
        pages=result.pages,
        records=[
            PreviewRecord(
                native_id=record.native_id,
                account_name=record.account_name,
                display_name=record.display_name,
                email=record.email,
                manager=record.manager,
                department=record.department,
                title=record.title,
                location=record.location,
                entitlements=list(record.entitlements),
                attributes=dict(record.attributes),
            )
            for record in result.records
        ],
        skipped_reasons=list(result.skipped_reasons),
        warnings=[],
    )
