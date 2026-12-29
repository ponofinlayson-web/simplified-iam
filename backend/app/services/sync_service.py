"""Sync orchestration: run lifecycle, snapshot fetch, apply, audit and scheduler."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.models.account import Account
from app.models.mixins import utcnow
from app.models.source import DataSource, SourceFile
from app.models.sync import EMPTY_STATS, SyncRun
from app.schemas.source import DelimitedFileConfig, EntraConfig, LDAPConfig
from app.services.aggregation import AggregationError, apply_snapshot
from app.services.connectors import ConnectorError, fetch_snapshot
from app.services.connectors.delimited_file import MappedRecord, preview_file
from app.services.connectors.delimited_file import parse_records as parse_file
from app.services.correlation import correlate_source
from app.services.delta_state import get_delta_state, write_delta_state

logger = logging.getLogger("simplified-iam.sync")

MAX_LOG_LINES = 200


class SyncError(RuntimeError):
    """Raised when a sync cannot be started or completed."""


def _merge_stats(**overrides: int) -> dict[str, int]:
    stats = dict(EMPTY_STATS)
    stats.update({key: int(value) for key, value in overrides.items()})
    return stats


def _append_log(run: SyncRun, line: str) -> None:
    run.logs = (run.logs or [])[-(MAX_LOG_LINES - 1) :] + [line]


async def _claim_run(db: AsyncSession, source: DataSource, trigger: str) -> SyncRun | None:
    """Create a running SyncRun, or None when the source already has one in flight."""
    source_id = source.id
    if trigger == "schedule":
        pending = await db.scalar(
            select(SyncRun.id).where(
                SyncRun.source_id == source_id, SyncRun.status.in_(("pending", "running"))
            )
        )
        if pending is not None:
            return None
    run = SyncRun(
        source_id=source_id,
        status="running",
        trigger=trigger,
        started_at=utcnow(),
        stats=dict(EMPTY_STATS),
        logs=[],
    )
    db.add(run)
    try:
        await db.flush()
    except Exception:
        await db.rollback()
        logger.info("Sync for source %s already in flight", source_id)
        return None
    return run


async def _finish(db: AsyncSession, run: SyncRun, *, status: str, error: str | None = None) -> None:
    run.status = status
    run.finished_at = utcnow()
    run.error = error
    if error:
        _append_log(run, f"ERROR: {error}")
    await db.flush()


async def _load_snapshot(source: DataSource, db: AsyncSession) -> tuple[list[Any], str]:
    """Fetch the latest stored file for a source and parse it into records."""
    source_file = await db.scalar(
        select(SourceFile)
        .where(SourceFile.source_id == source.id)
        .order_by(SourceFile.id.desc())
        .limit(1)
    )
    if source_file is None:
        raise SyncError("No file uploaded for this source yet")
    config = DelimitedFileConfig.model_validate(source.connector_config)
    records = parse_file(source_file.content, source_file.filename, config)
    return records, source_file.filename


@dataclass
class SnapshotFetch:
    """A fetched snapshot plus connector counters that belong in the run stats."""

    records: list[Any]
    label: str
    entitlement_catalog: list[dict[str, Any]] = field(default_factory=list)
    entries_skipped: int = 0
    bind_account_skipped: int = 0
    pages: int = 0
    app_roles: int = 0
    directory_roles: int = 0
    membership_mode: str | None = None
    # Phase O: connector-specific counters that land in the run stats / log.
    counters: dict[str, int] = field(default_factory=dict)
    # Phase O2: delta aggregation metadata + the new state to persist on a successful run.
    delta: dict[str, Any] = field(default_factory=dict)


async def fetch_source_snapshot(source: DataSource, db: AsyncSession) -> SnapshotFetch:
    """Fetch a source snapshot.

    Directory reads happen over the network with **no transaction held**: callers commit
    the claimed run first, so a slow or hanging directory never blocks writers and never
    leaves a half-applied run behind. File snapshots are read from the local database.
    """
    if source.source_type == "ldap":
        config = LDAPConfig.model_validate(source.connector_config or {})
        state = await get_delta_state(db, source.id)
        delta_input = _delta_input(config.delta_enabled, state, kind="ldap")
        payload = await fetch_snapshot(
            "ldap", dict(source.connector_config or {}), source.connector_secret, delta=delta_input
        )
        records, delta = await _finalize_delta_records(
            db, source, list(payload["accounts"]), payload.get("delta") or {}
        )
        return SnapshotFetch(
            records=records,
            label="directory",
            entitlement_catalog=list(payload["entitlements"]),
            entries_skipped=int(payload.get("entries_skipped", 0)),
            bind_account_skipped=int(payload.get("bind_account_skipped", 0)),
            pages=int(payload.get("pages", 0)),
            delta=delta,
        )
    if source.source_type == "entra":
        config = EntraConfig.model_validate(source.connector_config or {})
        state = await get_delta_state(db, source.id)
        delta_input = _delta_input(config.delta_enabled, state, kind="entra")
        payload = await fetch_snapshot(
            "entra", dict(source.connector_config or {}), source.connector_secret, delta=delta_input
        )
        records, delta = await _finalize_delta_records(
            db, source, list(payload["accounts"]), payload.get("delta") or {}
        )
        return SnapshotFetch(
            records=records,
            label="Microsoft Graph",
            entitlement_catalog=list(payload["entitlements"]),
            entries_skipped=int(payload.get("entries_skipped", 0)),
            pages=int(payload.get("pages", 0)),
            app_roles=int(payload.get("app_roles", 0)),
            directory_roles=int(payload.get("directory_roles", 0)),
            membership_mode=str(payload.get("membership_mode") or ""),
            delta=delta,
        )
    if source.source_type == "web_api":
        payload = await fetch_snapshot(
            "web_api", dict(source.connector_config or {}), source.connector_secret
        )
        return SnapshotFetch(
            records=list(payload["accounts"]),
            label="Web API",
            entitlement_catalog=list(payload["entitlements"]),
            entries_skipped=int(payload.get("entries_skipped", 0)),
            pages=int(payload.get("pages", 0)),
        )
    if source.source_type == "scim":
        payload = await fetch_snapshot(
            "scim", dict(source.connector_config or {}), source.connector_secret
        )
        return SnapshotFetch(
            records=list(payload["accounts"]),
            label="SCIM 2.0",
            entitlement_catalog=list(payload["entitlements"]),
            entries_skipped=int(payload.get("entries_skipped", 0)),
            pages=int(payload.get("pages", 0)),
            membership_mode=str(payload.get("membership_mode") or ""),
            counters={key: int(payload.get(key, 0)) for key in ("groups", "inactive_users")},
        )
    if source.source_type == "google_workspace":
        payload = await fetch_snapshot(
            "google_workspace", dict(source.connector_config or {}), source.connector_secret
        )
        return SnapshotFetch(
            records=list(payload["accounts"]),
            label="Google Workspace",
            entitlement_catalog=list(payload["entitlements"]),
            entries_skipped=int(payload.get("entries_skipped", 0)),
            pages=int(payload.get("pages", 0)),
            counters={
                key: int(payload.get(key, 0))
                for key in (
                    "groups",
                    "roles",
                    "suspended",
                    "super_admins",
                    "delegated_admins",
                    "privileged_accounts",
                )
            },
        )
    records, filename = await _load_snapshot(source, db)
    return SnapshotFetch(records=records, label=filename)


def _delta_input(enabled: bool, state: Any, *, kind: str) -> dict[str, Any] | None:
    """Build the delta state handed to a connector, or ``None`` when delta is disabled."""
    if not enabled:
        return None
    if kind == "entra":
        return {
            "users_delta_link": getattr(state, "users_delta_link", None),
            "groups_delta_link": getattr(state, "groups_delta_link", None),
        }
    return {
        "watermark": getattr(state, "watermark", None),
        "cookie": getattr(state, "cookie", None),
    }


def _account_to_record(account: Account) -> MappedRecord:
    """Reconstruct a MappedRecord from a stored account (for the delta merge)."""
    record = MappedRecord(native_id=account.native_id)
    record.account_name = account.account_name
    record.display_name = account.display_name
    record.email = account.email
    attributes = dict(account.attributes or {})
    record.attributes = attributes
    for attr_name in ("first_name", "last_name", "manager", "department", "title", "location"):
        value = attributes.get(attr_name)
        if value is not None:
            setattr(record, attr_name, value)
    record.entitlements = [entitlement.name for entitlement in account.entitlements]
    return record


async def _merge_delta_records(
    db: AsyncSession,
    source: DataSource,
    records: list[MappedRecord],
    *,
    removed_ids: list[str],
    current_ids: list[str] | None,
) -> tuple[list[MappedRecord], int]:
    """Merge a delta subset into the previous full snapshot (from the DB).

    ``apply_snapshot`` is unchanged and expects a full account list; this rebuilds that list
    from the stored accounts minus the removals, overlaid with the changed records. Returns
    ``(full_records, removed_count)``.
    """
    existing = (
        (await db.execute(select(Account).where(Account.source_id == source.id))).scalars().all()
    )
    by_id = {account.native_id: account for account in existing}
    if current_ids is not None:
        current = set(current_ids)
        removed = [native_id for native_id in by_id if native_id not in current]
    else:
        removed = list(dict.fromkeys(removed_ids or []))
    removed_set = set(removed)
    merged: dict[str, MappedRecord] = {}
    for native_id, account in by_id.items():
        if native_id in removed_set:
            continue
        merged[native_id] = _account_to_record(account)
    for record in records:
        merged[record.native_id] = record
    return list(merged.values()), len(removed)


async def _finalize_delta_records(
    db: AsyncSession, source: DataSource, records: list[MappedRecord], delta_payload: dict[str, Any]
) -> tuple[list[MappedRecord], dict[str, Any]]:
    """Normalise the connector's delta payload and merge when it was a true delta run.

    Always returns the final ``records`` (full for apply_snapshot) and a ``delta`` dict that
    carries the per-run counters and the state to persist.
    """
    if not delta_payload:
        return records, {}
    removed_count = 0
    if delta_payload.get("used_delta"):
        records, removed_count = await _merge_delta_records(
            db,
            source,
            records,
            removed_ids=list(delta_payload.get("removed_ids") or []),
            current_ids=delta_payload.get("current_ids"),
        )
    records_fetched = int(delta_payload.get("records_fetched", len(records)))
    return records, {
        "used_delta": bool(delta_payload.get("used_delta")),
        "full": bool(delta_payload.get("full", not delta_payload.get("used_delta"))),
        "records_fetched": records_fetched,
        "records_changed": (
            records_fetched + removed_count if delta_payload.get("used_delta") else 0
        ),
        "removed": removed_count,
        "users_delta_link": delta_payload.get("users_delta_link"),
        "groups_delta_link": delta_payload.get("groups_delta_link"),
        "watermark": delta_payload.get("watermark"),
        "cookie": delta_payload.get("cookie"),
        "mechanism": delta_payload.get("mechanism"),
    }


def _transport_details(source: DataSource) -> dict[str, Any]:
    """Encryption/verification details for the audit entry of an LDAP sync."""
    if source.source_type != "ldap":
        return {}
    try:
        config = LDAPConfig.model_validate(source.connector_config or {})
    except ValueError:
        return {}
    details: dict[str, Any] = {"encryption": config.encryption_mode}
    warnings = config.warnings()
    if warnings:
        details["warnings"] = warnings
    return details


async def _apply_catalog(db: AsyncSession, source: DataSource, *, actor: str) -> list[str]:
    """Auto-link the source's fresh entitlements to the role catalog after a sync.

    The catalog is an add-on: any failure is logged and swallowed so it can never fail the
    aggregation run itself.
    """
    from app.services.catalog.effects import apply_to_source

    try:
        stats = await apply_to_source(db, source.id, actor=actor)
    except Exception as exc:  # noqa: BLE001 - the sync must succeed regardless of the catalog
        logger.warning("Catalog auto-link failed for source %s: %s", source.id, exc)
        return [f"Catalog auto-link skipped: {exc.__class__.__name__}"]
    if stats["linked"] or stats["suggested"]:
        return [
            "Catalog: " + ", ".join(f"{count} {name}" for name, count in stats.items() if count)
        ]
    return []


async def _verify_remediation_tasks(
    db: AsyncSession, source_id: int, *, actor: str
) -> dict[str, int]:
    """Sync-end hook for Phase H remediation verification; never fails the sync itself."""
    try:
        from app.services.remediation import verify_after_sync

        return await verify_after_sync(db, source_id, actor=actor)
    except Exception as exc:  # pragma: no cover - defensive: verification must not break sync
        logger.warning("Remediation verification after sync failed: %s", exc)
        return {"detected": 0, "still_present": 0}


async def _evaluate_policies(db: AsyncSession, source_id: int, *, actor: str) -> dict[str, int]:
    """Sync-end hook for Phase I SoD + risk evaluation; never fails the sync itself."""
    try:
        from app.services.policy_hooks import sync_end

        return await sync_end(db, source_id=source_id, actor=actor)
    except Exception as exc:  # pragma: no cover - defensive: evaluation must not break sync
        logger.warning("Policy evaluation after sync failed: %s", exc)
        return {
            "policies_evaluated": 0,
            "violations_opened": 0,
            "violations_resolved": 0,
            "risk_evaluated": 0,
        }


async def _capture_lifecycle_state(db: AsyncSession, source_id: int) -> dict[int, dict[str, Any]]:
    """Pre-sync lifecycle snapshot; a failure returns an empty snapshot (derivation is skipped)."""
    try:
        from app.services.lifecycle import capture_state

        return await capture_state(db, source_id)
    except Exception as exc:  # pragma: no cover - defensive: derivation must not break sync
        logger.warning("Lifecycle state capture before sync failed: %s", exc)
        return {}


async def _derive_lifecycle_events(
    db: AsyncSession,
    source: DataSource,
    run: SyncRun,
    before: dict[int, dict[str, Any]],
) -> dict[str, int]:
    """Sync-end hook for Phase L lifecycle events; never fails the sync itself."""
    try:
        from app.services.lifecycle import derive_events

        return await derive_events(db, source, run, before)
    except Exception as exc:  # pragma: no cover - defensive: derivation must not break sync
        logger.warning("Lifecycle event derivation after sync failed: %s", exc)
        return {}


async def run_sync(
    db: AsyncSession,
    source: DataSource,
    *,
    trigger: str = "manual",
    actor: str = "system",
    ip_address: str | None = None,
) -> SyncRun:
    """Execute one aggregation run for a source (records SyncRun + audit entry).

    The claimed run is committed before the snapshot is fetched so that directory reads
    never run inside a database transaction.
    """
    run = await _claim_run(db, source, trigger)
    if run is None:
        raise SyncError("A sync run is already in progress for this source")
    _append_log(run, f"Started {trigger} sync for source '{source.name}'")
    await db.commit()
    # Capture plain values now: after a rollback the ORM instance can no longer be read.
    run_id = run.id
    source_id, source_name, started_at = source.id, source.name, run.started_at
    initial_logs = list(run.logs or [])
    try:
        snapshot = await fetch_source_snapshot(source, db)
        _append_log(
            run,
            f"Parsed {len(snapshot.records)} records from {snapshot.label}"
            + (f" ({snapshot.pages} page(s))" if snapshot.pages else ""),
        )
        # Phase L: snapshot the pre-sync state for the lifecycle-event derivation below.
        before = await _capture_lifecycle_state(db, source_id)
        result = await apply_snapshot(
            db,
            source,
            snapshot.records,
            entitlement_catalog=snapshot.entitlement_catalog,
            run_id=run.id,
        )
        linked = await correlate_source(db, source.id, source.correlation_config)
        result.accounts_linked += linked
        result.entries_skipped += snapshot.entries_skipped
        _append_log(run, f"Correlated {linked} account(s)")
        result.logs.extend(await _apply_catalog(db, source, actor=actor))
        verification = await _verify_remediation_tasks(db, source.id, actor=actor)
        if verification["detected"] or verification["still_present"]:
            result.logs.append(
                f"Verified {verification['detected']} remediation task(s) as removed, "
                f"{verification['still_present']} still present"
            )
        # Phase I: policies and risk signals are re-evaluated when a sync ends (never fails it).
        policy_counts = await _evaluate_policies(db, source.id, actor=actor)
        if policy_counts["violations_opened"] or policy_counts["violations_resolved"]:
            result.logs.append(
                f"Policies: {policy_counts['violations_opened']} violation(s) opened or updated, "
                f"{policy_counts['violations_resolved']} resolved"
            )
        # Phase L: derive lifecycle events from the sync diff (never fails the sync).
        lifecycle_counts = await _derive_lifecycle_events(db, source, run, before)
        if any(lifecycle_counts.values()):
            result.logs.append(
                "Lifecycle events: "
                + ", ".join(f"{count} {name}" for name, count in lifecycle_counts.items() if count)
            )
        if snapshot.bind_account_skipped:
            _append_log(run, f"Skipped {snapshot.bind_account_skipped} bind account entry")
        if snapshot.entries_skipped:
            _append_log(run, f"Skipped {snapshot.entries_skipped} entries without an account id")
        if snapshot.app_roles:
            _append_log(
                run,
                f"Collected {snapshot.app_roles} app role assignment(s) as entitlements",
            )
        if snapshot.directory_roles:
            _append_log(
                run,
                f"Collected {snapshot.directory_roles} directory role assignment(s)"
                " as entitlements",
            )
        if snapshot.membership_mode:
            _append_log(run, f"Group membership resolved via {snapshot.membership_mode}")
        summary = ", ".join(
            f"{value} {key.replace('_', ' ')}" for key, value in snapshot.counters.items() if value
        )
        if summary:
            _append_log(run, f"Collected {summary}")
        if snapshot.delta:
            if snapshot.delta.get("used_delta"):
                _append_log(
                    run,
                    f"Delta sync: fetched {snapshot.delta.get('records_fetched', 0)} changed "
                    f"record(s), {snapshot.delta.get('removed', 0)} removed "
                    f"(mechanism {snapshot.delta.get('mechanism')})",
                )
            else:
                fetched = snapshot.delta.get("records_fetched", len(snapshot.records))
                _append_log(
                    run,
                    f"Full sync: fetched {fetched} record(s) "
                    f"(mechanism {snapshot.delta.get('mechanism')})",
                )
        run.stats = result.as_stats()
        run.stats["pages_fetched"] = snapshot.pages
        run.stats["records_mapped"] = len(snapshot.records)
        run.stats.update(snapshot.counters)
        if snapshot.delta:
            run.stats["delta"] = bool(snapshot.delta.get("used_delta"))
            run.stats["full"] = bool(snapshot.delta.get("full"))
            run.stats["records_fetched"] = int(snapshot.delta.get("records_fetched", 0))
            run.stats["records_changed"] = int(snapshot.delta.get("records_changed", 0))
        for line in result.logs:
            _append_log(run, line)
        await _finish(db, run, status="success")
        if snapshot.delta:
            await write_delta_state(
                db,
                source.id,
                users_delta_link=snapshot.delta.get("users_delta_link"),
                groups_delta_link=snapshot.delta.get("groups_delta_link"),
                watermark=snapshot.delta.get("watermark"),
                cookie=snapshot.delta.get("cookie"),
                mechanism=snapshot.delta.get("mechanism"),
            )
        source.last_sync_at = utcnow()
        source.next_sync_at = (
            utcnow() + timedelta(minutes=source.sync_interval_minutes)
            if source.sync_interval_minutes
            else None
        )
        await append_audit(
            db,
            actor=actor,
            action="sync.run",
            entity_type="sync_run",
            entity_id=run.id,
            details={
                "source_id": source.id,
                "source_name": source.name,
                "trigger": trigger,
                "status": "success",
                "stats": run.stats,
                **_transport_details(source),
            },
            ip_address=ip_address,
        )
        await db.commit()
        await db.refresh(run)
        return run
    except AggregationError as exc:
        error = str(exc)
        await _fail(
            db,
            run_id,
            initial_logs,
            error,
            actor,
            trigger,
            source_id,
            source_name,
            started_at,
        )
        raise SyncError(error) from exc
    except (ConnectorError, SyncError) as exc:
        error = str(exc)
        await _fail(
            db,
            run_id,
            initial_logs,
            error,
            actor,
            trigger,
            source_id,
            source_name,
            started_at,
        )
        raise SyncError(error) from exc
    except Exception as exc:
        error = str(exc) or exc.__class__.__name__
        await _fail(
            db,
            run_id,
            initial_logs,
            error,
            actor,
            trigger,
            source_id,
            source_name,
            started_at,
        )
        raise


async def _fail(
    db: AsyncSession,
    run_id: int | None,
    initial_logs: list[str],
    error: str,
    actor: str,
    trigger: str,
    source_id: int,
    source_name: str,
    started_at: Any,
) -> None:
    """Roll back the failed transaction and record a failed run + audit entry.

    The claimed run row was already committed (the directory is read without a
    transaction), so the existing row is updated rather than duplicated. Only plain
    values captured before the rollback are used, because the ORM instance is expired.
    """
    await db.rollback()
    try:
        if run_id is not None:
            existing = await db.get(SyncRun, run_id)
            if existing is not None:
                existing.status = "failed"
                existing.finished_at = utcnow()
                existing.error = error
                existing.logs = list(initial_logs)[-MAX_LOG_LINES:]
                if not existing.started_at:
                    existing.started_at = started_at or utcnow()
                await db.flush()
                failed = existing
            else:  # pragma: no cover - defensive
                failed = await _new_failed_run(
                    db, source_id, trigger, started_at, error, initial_logs
                )
        else:  # pragma: no cover - defensive
            failed = await _new_failed_run(db, source_id, trigger, started_at, error, initial_logs)
        await append_audit(
            db,
            actor=actor,
            action="sync.run",
            entity_type="sync_run",
            entity_id=failed.id,
            details={
                "source_id": source_id,
                "source_name": source_name,
                "trigger": trigger,
                "status": "failed",
                "error": error,
            },
            ip_address=None,
        )
        await db.commit()
    except Exception:
        await db.rollback()
        logger.exception("Could not record failed sync run for source %s", source_id)


async def _new_failed_run(
    db: AsyncSession,
    source_id: int,
    trigger: str,
    started_at: Any,
    error: str,
    logs: list[str],
) -> SyncRun:
    """Insert a failed run row (only used when no run was claimed)."""
    failed = SyncRun(
        source_id=source_id,
        status="failed",
        trigger=trigger,
        started_at=started_at or utcnow(),
        finished_at=utcnow(),
        stats=dict(EMPTY_STATS),
        error=error,
        logs=list(logs)[-MAX_LOG_LINES:],
    )
    db.add(failed)
    await db.flush()
    return failed


async def preview_from_bytes(
    content: bytes, filename: str, config: dict[str, Any], limit: int = 20
) -> dict[str, Any]:
    """Build a preview payload from raw file bytes."""
    parsed = DelimitedFileConfig.model_validate(config)
    return preview_file(content, filename, parsed, limit=limit)


async def list_runs(
    db: AsyncSession, source_id: int | None = None, limit: int = 50, offset: int = 0
) -> tuple[list[SyncRun], int]:
    """List sync runs, newest first."""
    query = select(SyncRun)
    count_query = select(func.count()).select_from(SyncRun)
    if source_id is not None:
        query = query.where(SyncRun.source_id == source_id)
        count_query = count_query.where(SyncRun.source_id == source_id)
    total = int(await db.scalar(count_query) or 0)
    rows = (
        (await db.execute(query.order_by(SyncRun.id.desc()).limit(limit).offset(offset)))
        .scalars()
        .all()
    )
    return list(rows), total


async def run_due_sources(db: AsyncSession) -> int:
    """Enqueue and run due scheduled sources. Returns the number of runs started."""
    now = utcnow()
    due = (
        (
            await db.execute(
                select(DataSource).where(
                    DataSource.is_active.is_(True),
                    DataSource.sync_interval_minutes.is_not(None),
                    DataSource.next_sync_at.is_not(None),
                    DataSource.next_sync_at <= now,
                )
            )
        )
        .scalars()
        .all()
    )
    started = 0
    for source in due:
        try:
            await run_sync(db, source, trigger="schedule")
            started += 1
        except SyncError as exc:
            logger.warning("Scheduled sync for source %s skipped: %s", source.id, exc)
    if started == 0:
        await db.rollback()
    return started


async def scheduler_tick(db: AsyncSession) -> int:
    """Thin wrapper: run the scheduler's registered jobs on this session.

    Kept so existing callers and tests work after the scheduler moved to ``app.core.scheduler``.
    """
    from app.core.scheduler import run_jobs_on_session

    return await run_jobs_on_session(db)


async def due_sources(db: AsyncSession) -> list[DataSource]:
    """Return sources whose next scheduled sync is due."""
    return list(
        (
            await db.execute(
                select(DataSource).where(
                    DataSource.is_active.is_(True),
                    DataSource.sync_interval_minutes.is_not(None),
                    DataSource.next_sync_at.is_not(None),
                    DataSource.next_sync_at <= utcnow(),
                )
            )
        )
        .scalars()
        .all()
    )


async def cancel_stale_runs(db: AsyncSession, older_than_minutes: int = 60) -> int:
    """Mark long-running runs as cancelled (housekeeping for crashed workers)."""
    cutoff = utcnow() - timedelta(minutes=older_than_minutes)
    result = await db.execute(
        update(SyncRun)
        .where(SyncRun.status.in_(("pending", "running")), SyncRun.started_at < cutoff)
        .values(status="cancelled", finished_at=utcnow(), error="Run cancelled: worker stopped")
    )
    await db.commit()
    return result.rowcount or 0


def run_duration(run: SyncRun) -> float | None:
    """Duration of a run in seconds, when both timestamps are present."""
    if isinstance(run.started_at, datetime) and isinstance(run.finished_at, datetime):
        return round((run.finished_at - run.started_at).total_seconds(), 3)
    return None
