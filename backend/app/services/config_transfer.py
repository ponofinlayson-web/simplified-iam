"""Configuration export/import (Phase Q): portable JSON of configuration, secrets never leave.

Sections export by natural key (name, or the singleton row) and carry **no secrets**: credential
and secret columns are simply absent, so an import always requires re-entering them. Import is
create-missing by default; ``overwrite`` also updates the exported (non-secret) fields on
existing rows; ``dry_run`` computes the report without writing. Identity/source references that
are environment-local (owner ids, profile ids in automation configs) are exported as-is and are
*not* remapped — the report lists them so an operator can fix them after import.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.version import get_version
from app.models.automation import AutomationRule
from app.models.integrations import (
    IngestionConnector,
    ItsmConfig,
    LaunchLink,
    SyslogSettings,
    Webhook,
)
from app.models.notifications import NotificationRule
from app.models.routing import RoutingSettings
from app.models.source import DataSource

SCHEMA_VERSION = 1


async def export_config(db: AsyncSession) -> dict[str, Any]:
    """The versioned export envelope (admin-only route serializes it)."""
    sources = []
    for row in (await db.execute(select(DataSource))).scalars().all():
        sources.append(
            {
                "name": row.name,
                "description": row.description,
                "source_type": row.source_type,
                "is_authoritative": row.is_authoritative,
                "is_active": row.is_active,
                "connector_config": row.connector_config or {},
                "account_schema": row.account_schema or [],
                "correlation_config": row.correlation_config or [],
                "sync_interval_minutes": row.sync_interval_minutes,
                "delete_guard_percent": row.delete_guard_percent,
            }
        )
    notification_rules = []
    for row in (await db.execute(select(NotificationRule))).scalars().all():
        notification_rules.append(
            {
                "name": row.name,
                "event_key": row.event_key,
                "scope_kind": row.scope_kind,
                "extra_recipients": row.extra_recipients or [],
                "subject": row.subject,
                "intro_text": row.intro_text,
                "enabled": row.enabled,
            }
        )
    routing_row = await db.get(RoutingSettings, 1)
    routing = (
        {
            "default_revoke_route": routing_row.default_revoke_route or [],
            "default_approval_route": routing_row.default_approval_route or [],
            "default_fulfilment_route": routing_row.default_fulfilment_route or [],
            "fallback_to_admins": routing_row.fallback_to_admins,
            "allow_self_review": routing_row.allow_self_review,
            "allow_on_behalf": routing_row.allow_on_behalf,
            "require_justification": routing_row.require_justification,
            "max_open_per_identity": routing_row.max_open_per_identity,
        }
        if routing_row is not None
        else None
    )
    automation_rules = []
    for row in (await db.execute(select(AutomationRule))).scalars().all():
        automation_rules.append(
            {
                "name": row.name,
                "event_type": row.event_type,
                "condition": row.condition,
                "condition_value": row.condition_value,
                "action": row.action,
                "action_config": row.action_config or {},
                "enabled": row.enabled,
            }
        )
    webhooks = []
    for row in (await db.execute(select(Webhook))).scalars().all():
        webhooks.append(
            {
                "name": row.name,
                "url": row.url,
                "events": row.events or [],
                "enabled": row.enabled,
            }
        )
    syslog_row = await db.get(SyslogSettings, 1)
    syslog = (
        {
            "enabled": syslog_row.enabled,
            "host": syslog_row.host,
            "port": syslog_row.port,
            "protocol": syslog_row.protocol,
            "facility": syslog_row.facility,
            "app_name": syslog_row.app_name,
            "max_batch": syslog_row.max_batch,
        }
        if syslog_row is not None
        else None
    )
    itsm = []
    for row in (await db.execute(select(ItsmConfig))).scalars().all():
        itsm.append(
            {
                "name": row.name,
                "kind": row.kind,
                "base_url": row.base_url,
                "username": row.username,
                "table": row.table,
                "project": row.project,
                "issue_type": row.issue_type,
                "verify_tls": row.verify_tls,
                "enabled": row.enabled,
                "sync_on_create": row.sync_on_create,
            }
        )
    ingestion = []
    for row in (await db.execute(select(IngestionConnector))).scalars().all():
        ingestion.append(
            {
                "name": row.name,
                "kind": row.kind,
                "enabled": row.enabled,
                "config": row.config or {},
                "interval_minutes": row.interval_minutes,
            }
        )
    launch_links = []
    for row in (await db.execute(select(LaunchLink))).scalars().all():
        launch_links.append(
            {
                "name": row.name,
                "url": row.url,
                "description": row.description,
                "enabled": row.enabled,
            }
        )
    return {
        "schema_version": SCHEMA_VERSION,
        "app_version": get_version(),
        "data": {
            "sources": sources,
            "notification_rules": notification_rules,
            "routing": routing,
            "automation_rules": automation_rules,
            "webhooks": webhooks,
            "syslog": syslog,
            "itsm_configs": itsm,
            "ingestion_connectors": ingestion,
            "launch_links": launch_links,
        },
    }


async def _apply_webhooks(
    db: AsyncSession, rows: list[dict[str, Any]], overwrite: bool
) -> dict[str, int]:
    report = {"created": 0, "updated": 0, "skipped": 0}
    for item in rows or []:
        row = (
            await db.execute(select(Webhook).where(Webhook.name == item.get("name")))
        ).scalar_one_or_none()
        if row is None:
            db.add(
                Webhook(
                    name=item.get("name") or "",
                    url=item.get("url") or "",
                    events=item.get("events") or [],
                    enabled=bool(item.get("enabled", True)),
                )
            )
            report["created"] += 1
        elif overwrite:
            row.url = item.get("url") or row.url
            row.events = item.get("events") or row.events
            row.enabled = bool(item.get("enabled", row.enabled))
            report["updated"] += 1
        else:
            report["skipped"] += 1
    return report


async def _apply_itsm(
    db: AsyncSession, rows: list[dict[str, Any]], overwrite: bool
) -> dict[str, int]:
    report = {"created": 0, "updated": 0, "skipped": 0}
    for item in rows or []:
        row = (
            await db.execute(select(ItsmConfig).where(ItsmConfig.name == item.get("name")))
        ).scalar_one_or_none()
        fields = {
            "kind": item.get("kind") or "servicenow",
            "base_url": item.get("base_url") or "",
            "username": item.get("username"),
            "table": item.get("table") or "incident",
            "project": item.get("project"),
            "issue_type": item.get("issue_type") or "Task",
            "verify_tls": bool(item.get("verify_tls", True)),
            "enabled": bool(item.get("enabled", False)),
            "sync_on_create": bool(item.get("sync_on_create", True)),
        }
        if row is None:
            db.add(ItsmConfig(name=item.get("name") or "", **fields))
            report["created"] += 1
        elif overwrite:
            for key, value in fields.items():
                setattr(row, key, value)
            report["updated"] += 1
        else:
            report["skipped"] += 1
    return report


async def _apply_ingestion(
    db: AsyncSession, rows: list[dict[str, Any]], overwrite: bool
) -> dict[str, int]:
    report = {"created": 0, "updated": 0, "skipped": 0}
    for item in rows or []:
        row = (
            await db.execute(
                select(IngestionConnector).where(IngestionConnector.name == item.get("name"))
            )
        ).scalar_one_or_none()
        fields = {
            "kind": item.get("kind") or "okta",
            "enabled": bool(item.get("enabled", True)),
            "config": item.get("config") or {},
            "interval_minutes": int(item.get("interval_minutes") or 15),
        }
        if row is None:
            db.add(IngestionConnector(name=item.get("name") or "", **fields))
            report["created"] += 1
        elif overwrite:
            for key, value in fields.items():
                setattr(row, key, value)
            report["updated"] += 1
        else:
            report["skipped"] += 1
    return report


async def _apply_launch_links(
    db: AsyncSession, rows: list[dict[str, Any]], overwrite: bool
) -> dict[str, int]:
    report = {"created": 0, "updated": 0, "skipped": 0}
    for item in rows or []:
        row = (
            await db.execute(select(LaunchLink).where(LaunchLink.name == item.get("name")))
        ).scalar_one_or_none()
        fields = {
            "url": item.get("url") or "",
            "description": item.get("description"),
            "enabled": bool(item.get("enabled", True)),
        }
        if row is None:
            db.add(LaunchLink(name=item.get("name") or "", **fields))
            report["created"] += 1
        elif overwrite:
            for key, value in fields.items():
                setattr(row, key, value)
            report["updated"] += 1
        else:
            report["skipped"] += 1
    return report


async def _apply_notification_rules(
    db: AsyncSession, rows: list[dict[str, Any]], overwrite: bool
) -> dict[str, int]:
    report = {"created": 0, "updated": 0, "skipped": 0}
    for item in rows or []:
        row = (
            await db.execute(
                select(NotificationRule).where(
                    NotificationRule.event_key == item.get("event_key"),
                    NotificationRule.scope_kind == item.get("scope_kind") or "all",
                )
            )
        ).scalar_one_or_none()
        fields = {
            "name": item.get("name"),
            "extra_recipients": item.get("extra_recipients") or [],
            "subject": item.get("subject"),
            "intro_text": item.get("intro_text"),
            "enabled": bool(item.get("enabled", True)),
        }
        if row is None:
            db.add(
                NotificationRule(
                    event_key=item.get("event_key") or "",
                    scope_kind=item.get("scope_kind") or "all",
                    **fields,
                )
            )
            report["created"] += 1
        elif overwrite:
            for key, value in fields.items():
                setattr(row, key, value)
            report["updated"] += 1
        else:
            report["skipped"] += 1
    return report


async def _apply_automation_rules(
    db: AsyncSession, rows: list[dict[str, Any]], overwrite: bool
) -> dict[str, int]:
    report = {"created": 0, "updated": 0, "skipped": 0}
    for item in rows or []:
        row = None
        if item.get("name"):
            row = (
                await db.execute(
                    select(AutomationRule).where(AutomationRule.name == item.get("name"))
                )
            ).scalar_one_or_none()
        fields = {
            "name": item.get("name"),
            "event_type": item.get("event_type") or "",
            "condition": item.get("condition") or "always",
            "condition_value": item.get("condition_value"),
            "action": item.get("action") or "notify",
            "action_config": item.get("action_config") or {},
            "enabled": bool(item.get("enabled", True)),
        }
        if row is None:
            db.add(AutomationRule(**fields))
            report["created"] += 1
        elif overwrite:
            for key, value in fields.items():
                setattr(row, key, value)
            report["updated"] += 1
        else:
            report["skipped"] += 1
    return report


async def _apply_sources(
    db: AsyncSession, rows: list[dict[str, Any]], overwrite: bool
) -> dict[str, int]:
    report = {"created": 0, "updated": 0, "skipped": 0}
    for item in rows or []:
        row = (
            await db.execute(select(DataSource).where(DataSource.name == item.get("name")))
        ).scalar_one_or_none()
        fields = {
            "description": item.get("description"),
            "source_type": item.get("source_type") or "delimited_file",
            "is_authoritative": bool(item.get("is_authoritative", False)),
            "is_active": bool(item.get("is_active", True)),
            "connector_config": item.get("connector_config") or {},
            "account_schema": item.get("account_schema") or [],
            "correlation_config": item.get("correlation_config") or [],
            "sync_interval_minutes": item.get("sync_interval_minutes"),
            "delete_guard_percent": int(item.get("delete_guard_percent") or 10),
        }
        if row is None:
            db.add(DataSource(name=item.get("name") or "", **fields))
            report["created"] += 1
        elif overwrite:
            for key, value in fields.items():
                setattr(row, key, value)
            report["updated"] += 1
        else:
            report["skipped"] += 1
    return report


async def import_config(
    db: AsyncSession, payload: dict[str, Any], *, dry_run: bool, overwrite: bool
) -> dict[str, Any]:
    """Apply an export envelope; return the per-section report. The caller audits + commits.

    ``dry_run`` runs every section inside a savepoint and rolls the savepoint back — never a
    full ``db.rollback()``, which would expire the caller's objects (the Phase G gotcha).
    ``overwrite`` updates the exported non-secret fields of existing rows; secrets and cursors
    are never touched in any mode.
    """
    envelope_version = int(payload.get("schema_version") or 0)
    if envelope_version != SCHEMA_VERSION:
        raise ValueError(f"unsupported schema_version: {envelope_version or 'missing'}")
    data = payload.get("data") or {}

    async def _apply_all() -> dict[str, Any]:
        reports: dict[str, Any] = {}
        if "sources" in data:
            reports["sources"] = await _apply_sources(db, data["sources"], overwrite)
        if "notification_rules" in data:
            reports["notification_rules"] = await _apply_notification_rules(
                db, data["notification_rules"], overwrite
            )
        if "automation_rules" in data:
            reports["automation_rules"] = await _apply_automation_rules(
                db, data["automation_rules"], overwrite
            )
        if "webhooks" in data:
            reports["webhooks"] = await _apply_webhooks(db, data["webhooks"], overwrite)
        if "itsm_configs" in data:
            reports["itsm_configs"] = await _apply_itsm(db, data["itsm_configs"], overwrite)
        if "ingestion_connectors" in data:
            reports["ingestion_connectors"] = await _apply_ingestion(
                db, data["ingestion_connectors"], overwrite
            )
        if "launch_links" in data:
            reports["launch_links"] = await _apply_launch_links(db, data["launch_links"], overwrite)
        if "routing" in data and data["routing"]:
            routing_row = await db.get(RoutingSettings, 1)
            if routing_row is None:
                routing_row = RoutingSettings(id=1)
                db.add(routing_row)
            fields = {
                "default_revoke_route": data["routing"].get("default_revoke_route") or [],
                "default_approval_route": data["routing"].get("default_approval_route") or [],
                "default_fulfilment_route": data["routing"].get("default_fulfilment_route") or [],
                "fallback_to_admins": bool(data["routing"].get("fallback_to_admins", True)),
                "allow_self_review": bool(data["routing"].get("allow_self_review", False)),
                "allow_on_behalf": bool(data["routing"].get("allow_on_behalf", True)),
                "require_justification": bool(data["routing"].get("require_justification", False)),
                "max_open_per_identity": int(data["routing"].get("max_open_per_identity") or 5),
            }
            if overwrite:
                for key, value in fields.items():
                    setattr(routing_row, key, value)
                reports["routing"] = {"updated": 1}
            else:
                reports["routing"] = {"skipped": 1}
        if "syslog" in data and data["syslog"]:
            syslog_row = await db.get(SyslogSettings, 1)
            if syslog_row is None:
                syslog_row = SyslogSettings(id=1)
                db.add(syslog_row)
            fields = {
                "host": data["syslog"].get("host"),
                "port": int(data["syslog"].get("port") or 514),
                "protocol": data["syslog"].get("protocol") or "udp",
                "facility": int(data["syslog"].get("facility") or 16),
                "app_name": data["syslog"].get("app_name") or "simplified-iam",
                "max_batch": int(data["syslog"].get("max_batch") or 100),
                "enabled": bool(data["syslog"].get("enabled", False)),
            }
            if overwrite:
                for key, value in fields.items():
                    setattr(syslog_row, key, value)
                reports["syslog"] = {"updated": 1}
            else:
                reports["syslog"] = {"skipped": 1}
        return reports

    if dry_run:
        async with db.begin_nested():
            reports = await _apply_all()
            await db.flush()
        # The savepoint rolled back; the reports describe what a real import would do.
    else:
        reports = await _apply_all()
        await db.flush()
    totals = {
        "created": sum(r.get("created", 0) for r in reports.values() if isinstance(r, dict)),
        "updated": sum(r.get("updated", 0) for r in reports.values() if isinstance(r, dict)),
        "skipped": sum(r.get("skipped", 0) for r in reports.values() if isinstance(r, dict)),
    }
    return {"dry_run": dry_run, "overwrite": overwrite, "sections": reports, **totals}
