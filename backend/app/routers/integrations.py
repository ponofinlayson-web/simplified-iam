"""Integration routes (Phase Q): syslog export, ITSM sync, ingestion, config transfer."""

from __future__ import annotations

import json
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.core.auth import AdminUser, ReadUser
from app.core.net import assert_outbound_url
from app.db import get_db
from app.models.integrations import (
    IngestedEvent,
    IngestionConnector,
    ItsmConfig,
)
from app.models.mixins import utcnow
from app.schemas.integrations import (
    ConfigImportIn,
    IngestedEventList,
    IngestedEventOut,
    IngestionConnectorIn,
    IngestionConnectorList,
    IngestionConnectorOut,
    ItsmConfigIn,
    ItsmConfigOut,
    PullResult,
    SyslogSettingsIn,
    SyslogSettingsOut,
    TestResult,
)
from app.services import ingestion as ingestion_service
from app.services import itsm as itsm_service
from app.services import syslog_export
from app.services.config_transfer import export_config, import_config

router = APIRouter(tags=["integrations"])


def _client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    return forwarded.split(",")[0].strip() if forwarded else None


def _guard_url(url: str) -> None:
    """SSRF-guard a server-fetched base URL."""
    try:
        assert_outbound_url(url)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------------------------------------------------------------- syslog export
@router.get("/api/audit/syslog/settings", response_model=SyslogSettingsOut)
async def read_syslog_settings(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> SyslogSettingsOut:
    row = await syslog_export.resolve_settings(db)
    return SyslogSettingsOut(
        enabled=row.enabled,
        host=row.host,
        port=row.port,
        protocol=row.protocol,
        facility=row.facility,
        app_name=row.app_name,
        max_batch=row.max_batch,
        source=row.source,
        updated_at=row.updated_at,
        cursor=await syslog_export.syslog_cursor(db),
    )


@router.put("/api/audit/syslog/settings", response_model=SyslogSettingsOut)
async def update_syslog_settings(
    payload: SyslogSettingsIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> SyslogSettingsOut:
    error = syslog_export.validate_settings(protocol=payload.protocol, facility=payload.facility)
    if error:
        raise HTTPException(status_code=422, detail=error)
    if payload.enabled and not payload.host:
        raise HTTPException(status_code=422, detail="host is required when enabled")
    row = await syslog_export.resolve_settings(db)
    before = {
        "enabled": row.enabled,
        "host": row.host,
        "port": row.port,
        "protocol": row.protocol,
        "facility": row.facility,
    }
    row.enabled = payload.enabled
    row.host = payload.host
    row.port = payload.port
    row.protocol = payload.protocol
    row.facility = payload.facility
    row.app_name = payload.app_name
    row.max_batch = payload.max_batch
    row.source = "db"
    row.updated_by = admin.username
    after = {
        "enabled": row.enabled,
        "host": row.host,
        "port": row.port,
        "protocol": row.protocol,
        "facility": row.facility,
    }
    await append_audit(
        db,
        actor=admin.username,
        action="syslog.settings_updated",
        entity_type="syslog_settings",
        entity_id="app",
        details={
            "changes": {
                k: {"before": before[k], "after": after[k]} for k in before if before[k] != after[k]
            }
        },
        ip_address=_client_ip(request),
    )
    await db.commit()
    return SyslogSettingsOut(
        enabled=row.enabled,
        host=row.host,
        port=row.port,
        protocol=row.protocol,
        facility=row.facility,
        app_name=row.app_name,
        max_batch=row.max_batch,
        source=row.source,
        updated_at=row.updated_at,
        cursor=await syslog_export.syslog_cursor(db),
    )


@router.post("/api/audit/syslog/test", response_model=TestResult)
async def test_syslog(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> TestResult:
    row = await syslog_export.resolve_settings(db)
    if not row.host:
        raise HTTPException(status_code=422, detail="Configure a host first")
    ok, error = await syslog_export.test_syslog(db, row)
    await append_audit(
        db,
        actor=admin.username,
        action="syslog.tested",
        entity_type="syslog_settings",
        entity_id="app",
        details={"ok": ok, "error": error, "host": row.host, "port": row.port},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return TestResult(ok=ok, error=error)


# ---------------------------------------------------------------- ITSM (ServiceNow / Jira)
def _itsm_out(row: ItsmConfig) -> ItsmConfigOut:
    return ItsmConfigOut(
        id=row.id,
        name=row.name,
        kind=row.kind,
        base_url=row.base_url,
        username=row.username,
        has_credential=row.has_credential,
        table=row.table,
        project=row.project,
        issue_type=row.issue_type,
        verify_tls=row.verify_tls,
        enabled=row.enabled,
        sync_on_create=row.sync_on_create,
        last_test_at=row.last_test_at,
        last_test_ok=row.last_test_ok,
        updated_at=row.updated_at,
    )


@router.get("/api/integrations/itsm")
async def list_itsm(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> dict:
    rows = (await db.execute(select(ItsmConfig).order_by(ItsmConfig.id))).scalars().all()
    return {"items": [_itsm_out(row).model_dump() for row in rows], "total": len(rows)}


@router.post("/api/integrations/itsm", response_model=ItsmConfigOut, status_code=201)
async def create_itsm(
    payload: ItsmConfigIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> ItsmConfigOut:
    error = itsm_service.validate_config(kind=payload.kind, base_url=payload.base_url)
    if error:
        raise HTTPException(status_code=422, detail=error)
    _guard_url(payload.base_url)
    row = ItsmConfig(
        name=payload.name,
        kind=payload.kind,
        base_url=payload.base_url,
        username=payload.username,
        credential=payload.credential,
        table=payload.table or "incident",
        project=payload.project,
        issue_type=payload.issue_type or "Task",
        verify_tls=payload.verify_tls,
        enabled=payload.enabled,
        sync_on_create=payload.sync_on_create,
        updated_by=admin.username,
    )
    db.add(row)
    await db.flush()
    if row.enabled:
        await _disable_other_itsm(db, row.id)
    await append_audit(
        db,
        actor=admin.username,
        action="itsm.config_updated",
        entity_type="itsm_config",
        entity_id=row.id,
        details={
            "name": row.name,
            "kind": row.kind,
            "base_url": row.base_url,
            "enabled": row.enabled,
        },
        ip_address=_client_ip(request),
    )
    await db.commit()
    return _itsm_out(row)


async def _disable_other_itsm(db: AsyncSession, keep_id: int) -> None:
    """One enabled connection at a time (resolve_config would refuse to pick between two)."""
    rows = (
        (await db.execute(select(ItsmConfig).where(ItsmConfig.enabled.is_(True)))).scalars().all()
    )
    for row in rows:
        if row.id != keep_id:
            row.enabled = False


async def _load_itsm(db: AsyncSession, config_id: int) -> ItsmConfig:
    row = await db.get(ItsmConfig, config_id)
    if row is None:
        raise HTTPException(status_code=404, detail="ITSM config not found")
    return row


@router.put("/api/integrations/itsm/{config_id}", response_model=ItsmConfigOut)
async def update_itsm(
    config_id: int,
    payload: ItsmConfigIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> ItsmConfigOut:
    row = await _load_itsm(db, config_id)
    error = itsm_service.validate_config(kind=payload.kind, base_url=payload.base_url)
    if error:
        raise HTTPException(status_code=422, detail=error)
    _guard_url(payload.base_url)
    row.name = payload.name
    row.kind = payload.kind
    row.base_url = payload.base_url
    row.username = payload.username
    if payload.credential is not None:
        row.credential = payload.credential
    row.table = payload.table or "incident"
    row.project = payload.project
    row.issue_type = payload.issue_type or "Task"
    row.verify_tls = payload.verify_tls
    row.enabled = payload.enabled
    row.sync_on_create = payload.sync_on_create
    row.updated_by = admin.username
    if row.enabled:
        await _disable_other_itsm(db, row.id)
    await append_audit(
        db,
        actor=admin.username,
        action="itsm.config_updated",
        entity_type="itsm_config",
        entity_id=row.id,
        details={"name": row.name, "enabled": row.enabled},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return _itsm_out(row)


@router.delete("/api/integrations/itsm/{config_id}", status_code=204)
async def delete_itsm(
    config_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> None:
    row = await _load_itsm(db, config_id)
    await append_audit(
        db,
        actor=admin.username,
        action="itsm.config_updated",
        entity_type="itsm_config",
        entity_id=row.id,
        details={"deleted": row.name},
        ip_address=_client_ip(request),
    )
    await db.delete(row)
    await db.commit()


@router.post("/api/integrations/itsm/{config_id}/test", response_model=TestResult)
async def test_itsm(
    config_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> TestResult:
    row = await _load_itsm(db, config_id)
    ok, error = await itsm_service.test_connection(db, row)
    row.last_test_at = utcnow()
    row.last_test_ok = ok
    await append_audit(
        db,
        actor=admin.username,
        action="itsm.tested",
        entity_type="itsm_config",
        entity_id=row.id,
        details={"ok": ok, "error": error},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return TestResult(ok=ok, error=error)


@router.post("/api/integrations/itsm/pump", response_model=dict)
async def pump_itsm(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: AdminUser,
) -> dict:
    """Manual pump (admin): pushes the queued operations and refreshes statuses."""
    return await itsm_service.pump(db)


# ---------------------------------------------------------------- ingestion connectors
def _ingestion_out(row: IngestionConnector) -> IngestionConnectorOut:
    return IngestionConnectorOut(
        id=row.id,
        name=row.name,
        kind=row.kind,
        enabled=row.enabled,
        config=dict(row.config or {}),
        has_credential=row.has_credential,
        interval_minutes=row.interval_minutes,
        last_pulled_at=row.last_pulled_at,
        last_error=row.last_error,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


@router.get("/api/integrations/ingestion", response_model=IngestionConnectorList)
async def list_ingestion(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> IngestionConnectorList:
    rows = (
        (await db.execute(select(IngestionConnector).order_by(IngestionConnector.id)))
        .scalars()
        .all()
    )
    return IngestionConnectorList(items=[_ingestion_out(row) for row in rows], total=len(rows))


def _validate_ingestion_payload(payload: IngestionConnectorIn) -> dict[str, Any] | None:
    """Validate kind/config/credential; return the credential JSON (None = keep existing)."""
    error = ingestion_service.validate_config(payload.kind, payload.config or {})
    if error:
        raise HTTPException(status_code=422, detail=error)
    if payload.credential is not None:
        error = ingestion_service.validate_credential(payload.kind, payload.credential)
        if error:
            raise HTTPException(status_code=422, detail=error)
    return payload.credential


@router.post("/api/integrations/ingestion", response_model=IngestionConnectorOut, status_code=201)
async def create_ingestion(
    payload: IngestionConnectorIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> IngestionConnectorOut:
    credential = _validate_ingestion_payload(payload)
    row = IngestionConnector(
        name=payload.name,
        kind=payload.kind,
        enabled=payload.enabled,
        config=payload.config or {},
        credential=json.dumps(credential) if credential is not None else None,
        interval_minutes=payload.interval_minutes,
        created_by=admin.username,
    )
    db.add(row)
    await db.flush()
    await append_audit(
        db,
        actor=admin.username,
        action="ingestion.connector_created",
        entity_type="ingestion_connector",
        entity_id=row.id,
        details={"name": row.name, "kind": row.kind, "enabled": row.enabled},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return _ingestion_out(row)


async def _load_ingestion(db: AsyncSession, connector_id: int) -> IngestionConnector:
    row = await db.get(IngestionConnector, connector_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Ingestion connector not found")
    return row


@router.put("/api/integrations/ingestion/{connector_id}", response_model=IngestionConnectorOut)
async def update_ingestion(
    connector_id: int,
    payload: IngestionConnectorIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> IngestionConnectorOut:
    row = await _load_ingestion(db, connector_id)
    credential = _validate_ingestion_payload(payload)
    row.name = payload.name
    row.kind = payload.kind
    row.enabled = payload.enabled
    row.config = payload.config or {}
    if credential is not None:
        row.credential = json.dumps(credential)
    row.interval_minutes = payload.interval_minutes
    await append_audit(
        db,
        actor=admin.username,
        action="ingestion.connector_updated",
        entity_type="ingestion_connector",
        entity_id=row.id,
        details={"name": row.name, "enabled": row.enabled},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return _ingestion_out(row)


@router.delete("/api/integrations/ingestion/{connector_id}", status_code=204)
async def delete_ingestion(
    connector_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> None:
    row = await _load_ingestion(db, connector_id)
    await append_audit(
        db,
        actor=admin.username,
        action="ingestion.connector_deleted",
        entity_type="ingestion_connector",
        entity_id=row.id,
        details={"name": row.name, "kind": row.kind},
        ip_address=_client_ip(request),
    )
    await db.delete(row)
    await db.commit()


@router.post("/api/integrations/ingestion/{connector_id}/pull", response_model=PullResult)
async def pull_ingestion(
    connector_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: AdminUser,
) -> PullResult:
    """One manual pull (admin); the scheduler pulls on the configured interval."""
    row = await _load_ingestion(db, connector_id)
    if not row.enabled:
        raise HTTPException(status_code=409, detail="Connector is disabled")
    result = await ingestion_service.pull_connector(db, row)
    return PullResult(**result)


@router.get("/api/integrations/ingestion/events", response_model=IngestedEventList)
async def list_ingested_events(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
    connector_id: int | None = None,
    actor: str | None = None,
    action: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> IngestedEventList:
    """Normalized inbound events (admin/auditor), newest first."""
    query = select(IngestedEvent)
    count_query = select(func.count()).select_from(IngestedEvent)
    filters = [
        column == value
        for column, value in (
            (IngestedEvent.connector_id, connector_id),
            (IngestedEvent.actor, actor),
            (IngestedEvent.action, action),
        )
        if value is not None
    ]
    for condition in filters:
        query = query.where(condition)
        count_query = count_query.where(condition)
    total = int(await db.scalar(count_query) or 0)
    rows = (
        (await db.execute(query.order_by(IngestedEvent.id.desc()).limit(limit).offset(offset)))
        .scalars()
        .all()
    )
    connector_names = {
        row.id: row.name for row in (await db.execute(select(IngestionConnector))).scalars().all()
    }
    items = [
        IngestedEventOut(
            id=row.id,
            connector_id=row.connector_id,
            connector_name=connector_names.get(row.connector_id),
            occurred_at=row.occurred_at,
            actor=row.actor,
            actor_ip=row.actor_ip,
            action=row.action,
            target=row.target,
            attributes=dict(row.attributes or {}),
            identity_id=row.identity_id,
            created_at=row.created_at,
        )
        for row in rows
    ]
    return IngestedEventList(items=items, total=total)


# ---------------------------------------------------------------- config transfer
@router.get("/api/config/export")
async def export(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> dict:
    envelope = await export_config(db)
    await append_audit(
        db,
        actor=admin.username,
        action="config.exported",
        entity_type="config",
        entity_id="app",
        details={
            "schema_version": envelope.get("schema_version"),
            "sections": sorted((envelope.get("data") or {}).keys()),
        },
        ip_address=_client_ip(request),
    )
    await db.commit()
    return envelope


@router.post("/api/config/import")
async def import_(
    payload: ConfigImportIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> dict:
    try:
        report = await import_config(
            db, payload.model_dump(), dry_run=payload.dry_run, overwrite=payload.overwrite
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await append_audit(
        db,
        actor=admin.username,
        action="config.imported",
        entity_type="config",
        entity_id="app",
        details={
            "dry_run": payload.dry_run,
            "overwrite": payload.overwrite,
            "created": report.get("created"),
            "updated": report.get("updated"),
            "skipped": report.get("skipped"),
        },
        ip_address=_client_ip(request),
    )
    if not payload.dry_run:
        await db.commit()
    return report
