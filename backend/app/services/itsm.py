"""ServiceNow / Jira remediation-task sync (Phase Q): outbox push + status pull.

- One enabled ``itsm_configs`` row drives the integration. Task transitions enqueue outbox rows
  (``create`` on open, ``close`` on done/cancelled) through :func:`enqueue_for_task` — same
  transaction as the transition, so a rolled-back decision never opens a ticket.
- The scheduler job (and the manual per-task push) pumps the queue: ServiceNow Table API or
  Jira REST v2, basic auth, SSRF-guarded base URL. Success writes the external ref/URL onto the
  task and audits ``remediation.external_synced`` (actor ``system`` on the scheduled path).
- Status pull refreshes ``external_status`` for *visibility only* — nothing a remote system says
  ever decides a SIA task; the technician still does.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.net import assert_outbound_url
from app.core.settings import get_settings
from app.models.integrations import ITSM_KINDS, ItsmConfig, ItsmSyncQueue
from app.models.mixins import utcnow
from app.models.remediation import RemediationTask

logger = logging.getLogger("simplified-iam.itsm")

PUMP_LIMIT = 20
STATUS_REFRESH_LIMIT = 20
QUEUE_BACKOFF_MINUTES = (1, 5, 15, 60)
QUEUE_MAX_ATTEMPTS = 8
DONE_TRANSITIONS = ("done", "resolved", "closed", "complete", "finish")


class ItsmError(RuntimeError):
    """A configuration or transport problem that is safe to surface as a 4xx/5xx detail."""


async def resolve_config(db: AsyncSession) -> ItsmConfig | None:
    """The enabled config, or None when the integration is off."""
    return (
        await db.execute(select(ItsmConfig).where(ItsmConfig.enabled.is_(True)))
    ).scalar_one_or_none()


def _auth(config: ItsmConfig) -> tuple[str, str] | None:
    if not config.username or not config.credential:
        return None
    return (config.username, config.credential)


def _client(config: ItsmConfig) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=config.base_url.rstrip("/"),
        auth=_auth(config),
        timeout=15,
        verify=config.verify_tls,
    )


async def enqueue_for_task(db: AsyncSession, task: RemediationTask, operation: str) -> None:
    """Queue one task operation when the integration is on (called on open/done/cancelled).

    Swallows its own failures (logged): a webhook/itsm problem must never roll back a task
    transition. ``create`` honours ``sync_on_create``; ``close`` always syncs.
    """
    try:
        config = await resolve_config(db)
        if config is None:
            return
        if operation == "create" and not config.sync_on_create:
            return
        db.add(
            ItsmSyncQueue(
                config_id=config.id,
                task_id=task.id,
                operation=operation,
                payload=_task_snapshot(task),
                status="pending",
                attempts=0,
                next_attempt_at=utcnow(),
            )
        )
        await db.flush()
    except Exception:  # noqa: BLE001 - never break the caller's transition
        logger.warning("itsm enqueue failed for task %s", getattr(task, "id", "?"), exc_info=True)


def _task_snapshot(task: RemediationTask) -> dict[str, Any]:
    """The ticket body fields, rendered from the task (no lookups at delivery time)."""
    summary = f"[SIA] {task.kind}: access for identity {task.identity_id}"
    return {
        "task_id": task.id,
        "kind": task.kind,
        "summary": summary,
        "identity_id": task.identity_id,
        "entitlement_id": task.entitlement_id,
        "source_id": task.source_id,
        "correlation_id": f"sia-task-{task.id}",
    }


async def claim_due(db: AsyncSession, *, limit: int = PUMP_LIMIT) -> list[int]:
    """Flip up to ``limit`` due pending rows to ``sending`` (one CAS each)."""
    moment = utcnow()
    candidates = (
        (
            await db.execute(
                select(ItsmSyncQueue.id)
                .where(ItsmSyncQueue.status == "pending", ItsmSyncQueue.next_attempt_at <= moment)
                .order_by(ItsmSyncQueue.next_attempt_at, ItsmSyncQueue.id)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    claimed: list[int] = []
    for row_id in candidates:
        result = await db.execute(
            update(ItsmSyncQueue)
            .where(ItsmSyncQueue.id == row_id, ItsmSyncQueue.status == "pending")
            .values(status="sending")
        )
        if result.rowcount == 1:
            claimed.append(int(row_id))
    await db.flush()
    return claimed


def _queue_backoff(attempts: int) -> int:
    """Backoff in minutes for the next attempt."""
    index = min(max(attempts, 1) - 1, len(QUEUE_BACKOFF_MINUTES) - 1)
    return QUEUE_BACKOFF_MINUTES[index]


async def _push_create(
    db: AsyncSession, config: ItsmConfig, task: RemediationTask, payload: dict[str, Any]
) -> tuple[str | None, str | None]:
    """Create the ticket; return (ref, url) or (None, error)."""
    if config.kind == "servicenow":
        body = {
            "short_description": payload["summary"],
            "description": payload["summary"],
            "correlation_id": payload["correlation_id"],
        }
        async with _client(config) as client:
            response = await client.post(f"/api/now/table/{config.table}", json=body)
        if response.status_code not in (200, 201):
            return None, f"http_{response.status_code}: {response.text[:200]}"
        result = response.json().get("result", {})
        sys_id = str(result.get("sys_id") or "")
        ref = sys_id or str(result.get("number") or "")
        url = f"{config.base_url.rstrip('/')}/{config.table}.do?sys_id={sys_id}" if sys_id else None
        return ref or None, url
    if config.kind == "jira":
        body = {
            "fields": {
                "project": {"key": config.project},
                "issuetype": {"name": config.issue_type or "Task"},
                "summary": payload["summary"],
                "description": payload["summary"],
            }
        }
        async with _client(config) as client:
            response = await client.post("/rest/api/2/issue", json=body)
        if response.status_code not in (200, 201):
            return None, f"http_{response.status_code}: {response.text[:200]}"
        key = str(response.json().get("key") or "")
        return key or None, f"{config.base_url.rstrip('/')}/browse/{key}" if key else None
    return None, f"unknown kind: {config.kind}"


async def _push_close(config: ItsmConfig, ref: str) -> str | None:
    """Close/resolve the ticket; return an error string or None."""
    if config.kind == "servicenow":
        async with _client(config) as client:
            response = await client.patch(
                f"/api/now/table/{config.table}/{ref}", json={"state": "7"}
            )
        if response.status_code != 200:
            return f"http_{response.status_code}: {response.text[:200]}"
        return None
    # Jira: discover transitions, prefer a done-shaped one, else the first.
    async with _client(config) as client:
        listing = await client.get(f"/rest/api/2/issue/{ref}/transitions")
        if listing.status_code != 200:
            return f"http_{listing.status_code}: {listing.text[:200]}"
        transitions = listing.json().get("transitions", [])
        if not transitions:
            return "no_transitions"
        chosen = transitions[0]
        for candidate in transitions:
            if str(candidate.get("name", "")).lower() in DONE_TRANSITIONS:
                chosen = candidate
                break
        response = await client.post(
            f"/rest/api/2/issue/{ref}/transitions", json={"transition": {"id": chosen["id"]}}
        )
    if response.status_code not in (200, 204):
        return f"http_{response.status_code}: {response.text[:200]}"
    return None


async def pull_status(config: ItsmConfig, ref: str) -> tuple[str | None, str | None]:
    """Read the remote status string; return (status, error)."""
    if config.kind == "servicenow":
        async with _client(config) as client:
            response = await client.get(
                f"/api/now/table/{config.table}/{ref}",
                params={"sysparm_fields": "state", "sysparm_display_value": "true"},
            )
        if response.status_code != 200:
            return None, f"http_{response.status_code}"
        return str((response.json().get("result") or {}).get("state") or ""), None
    async with _client(config) as client:
        response = await client.get(f"/rest/api/2/issue/{ref}", params={"fields": "status"})
    if response.status_code != 200:
        return None, f"http_{response.status_code}"
    fields = response.json().get("fields") or {}
    return str(((fields.get("status") or {}).get("name")) or ""), None


async def _process_row(db: AsyncSession, config: ItsmConfig, row: ItsmSyncQueue) -> str:
    """Push one claimed row; return the resulting row status."""
    task = await db.get(RemediationTask, row.task_id)
    if task is None:
        row.status = "skipped"
        row.last_error = "task_deleted"
        row.processed_at = utcnow()
        return row.status
    row.attempts = int(row.attempts or 0) + 1
    error: str | None
    try:
        assert_outbound_url(config.base_url)
    except RuntimeError as exc:
        error = f"url_blocked: {exc}"
    else:
        if row.operation == "create":
            ref, url = await _push_create(db, config, task, dict(row.payload or {}))
            error = None if ref else (url or "no_ref")
            if ref:
                task.external_system = config.kind
                task.external_ref = ref
                task.external_url = url
                task.external_synced_at = utcnow()
                from app.core.audit import append_audit

                await append_audit(
                    db,
                    actor="system",
                    action="remediation.external_synced",
                    entity_type="remediation_task",
                    entity_id=task.id,
                    details={"system": config.kind, "ref": ref, "operation": "create"},
                )
        else:
            ref = task.external_ref or ""
            error = "no_ref" if not ref else await _push_close(config, ref)
            if not error:
                task.external_status = "closed"
                task.external_synced_at = utcnow()
    if error is None:
        row.status = "done"
        row.last_error = None
        row.processed_at = utcnow()
    elif int(row.attempts) >= QUEUE_MAX_ATTEMPTS:
        row.status = "exhausted"
    else:
        row.status = "pending"
        row.last_error = error
        row.next_attempt_at = utcnow() + timedelta(minutes=_queue_backoff(int(row.attempts)))
    return row.status


async def pump(db: AsyncSession, *, limit: int = PUMP_LIMIT) -> dict[str, int]:
    """Pump the queue + refresh remote statuses. Commits; scheduler-safe."""
    stats = {"claimed": 0, "done": 0, "retried": 0, "exhausted": 0, "skipped": 0, "refreshed": 0}
    config = await resolve_config(db)
    if config is None:
        return stats
    claimed = await claim_due(db, limit=limit)
    stats["claimed"] = len(claimed)
    if claimed:
        rows = (
            (await db.execute(select(ItsmSyncQueue).where(ItsmSyncQueue.id.in_(claimed))))
            .scalars()
            .all()
        )
        for row in sorted(rows, key=lambda r: r.id):
            result = await _process_row(db, config, row)
            stats[
                "done"
                if result == "done"
                else "retried"
                if result == "pending"
                else "exhausted"
                if result == "exhausted"
                else "skipped"
            ] += 1
    # Status refresh for open linked tasks (visibility only, bounded per tick).
    open_tasks = (
        (
            await db.execute(
                select(RemediationTask)
                .where(
                    RemediationTask.status == "open",
                    RemediationTask.external_system == config.kind,
                    RemediationTask.external_ref.isnot(None),
                )
                .limit(STATUS_REFRESH_LIMIT)
            )
        )
        .scalars()
        .all()
    )
    for task in open_tasks:
        status, error = await pull_status(config, task.external_ref or "")
        if status is not None:
            if status != task.external_status:
                task.external_status = status
                task.external_synced_at = utcnow()
                stats["refreshed"] += 1
        else:
            logger.debug("status refresh failed for task %s: %s", task.id, error)
    await db.commit()
    return stats


async def test_connection(db: AsyncSession, config: ItsmConfig) -> tuple[bool, str | None]:
    """Probe the remote with a cheap read; returns (ok, error)."""
    try:
        assert_outbound_url(config.base_url)
    except RuntimeError as exc:
        return False, f"url_blocked: {exc}"
    try:
        async with _client(config) as client:
            if config.kind == "servicenow":
                response = await client.get(
                    f"/api/now/table/{config.table}", params={"sysparm_limit": 1}
                )
            else:
                response = await client.get("/rest/api/2/myself")
        if response.status_code == 200:
            return True, None
        return False, f"http_{response.status_code}: {response.text[:200]}"
    except Exception as exc:  # noqa: BLE001 - transport failures are the report
        return False, str(exc) or exc.__class__.__name__


def validate_config(*, kind: str, base_url: str) -> str | None:
    """Shape validation shared by the routes."""
    if kind not in ITSM_KINDS:
        return f"kind must be one of {', '.join(ITSM_KINDS)}"
    # ``http://`` is a demo/mock opt-in gated on the same switch that allows private URLs;
    # a production instance (SIA_ALLOW_PRIVATE_URLS unset) keeps https-only.
    demo_http = base_url.startswith("http://") and get_settings().allow_private_urls
    if not base_url.startswith("https://") and not demo_http:
        return "base_url must be https (http is allowed only in demo mode)"
    return None
