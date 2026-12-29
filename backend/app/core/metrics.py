"""Prometheus text exposition (no client library): request metrics and scrape-time gauges.

Request metrics are recorded in-process by a small middleware; the gauge values are computed on
scrape with cheap aggregate queries. Route labels are always the route *template*
(``/api/identities/{id}``), never a raw path, so cardinality stays bounded.
"""

from __future__ import annotations

import gc
import time
from collections import defaultdict
from threading import Lock
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.scheduler import job_stats
from app.core.version import get_version
from app.models.account import Account
from app.models.audit import AuditEntry
from app.models.campaign import Campaign, CampaignItem
from app.models.campaign_template import CampaignTemplateRun
from app.models.email import EmailMessage
from app.models.identity import Identity
from app.models.report import ReportRun
from app.models.requests import OPEN_REQUEST_STATUSES, AccessRequest
from app.models.sod import PolicyViolation
from app.models.sync import SyncRun

_START_TIME = time.monotonic()

_BUCKETS = (0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)

# (method, route, status_class) -> count
_request_counts: defaultdict[tuple[str, str, str], int] = defaultdict(int)
# (method, route) -> {"count": int, "sum": float, "buckets": list[int]}
_request_latency: dict[tuple[str, str], dict[str, Any]] = defaultdict(
    lambda: {"count": 0, "sum": 0.0, "buckets": [0] * len(_BUCKETS)}
)
_lock = Lock()


def _status_class(status_code: int) -> str:
    return f"{status_code // 100}xx"


def observe_request(method: str, route: str, status_code: int, latency: float) -> None:
    """Record one request (cheap; guarded by a lock only for the tiny critical section)."""
    key = (method, route, _status_class(status_code))
    with _lock:
        _request_counts[key] += 1
        entry = _request_latency[(method, route)]
        entry["count"] += 1
        entry["sum"] += latency
        buckets = entry["buckets"]
        for index, bound in enumerate(_BUCKETS):
            if latency <= bound:
                buckets[index] += 1


def route_template(request) -> str:  # noqa: ANN001
    """The route's path template, or ``unmatched`` when no route matched."""
    route = request.scope.get("route")
    if route is not None and getattr(route, "path", None):
        return route.path
    return "unmatched"


def _process_rss_bytes() -> float:
    try:
        with open("/proc/self/status", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("VmRSS:"):
                    return float(line.split()[1]) * 1024
    except OSError:
        pass
    return 0.0


def _gauge(name: str, value: float, *, help_text: str, labels: dict[str, str] | None = None) -> str:
    label_text = _format_labels(labels)
    head = f"# HELP {name} {help_text}\n# TYPE {name} gauge\n"
    return f"{head}{name}{label_text} {_format_value(value)}\n"


def _format_labels(labels: dict[str, str] | None) -> str:
    if not labels:
        return ""
    parts = ",".join(
        f'{key}="{value.replace(chr(92), chr(92) * 2).replace(chr(34), chr(92) + chr(34))}"'
        for key, value in labels.items()
    )
    return "{" + parts + "}"


def _format_value(value: float) -> str:
    if value == int(value):
        return str(int(value))
    return f"{value:.6f}".rstrip("0").rstrip(".")


async def collect_gauges(db: AsyncSession) -> list[str]:
    """Aggregate query gauges (one session on scrape)."""
    lines: list[str] = []

    async def count(model, where=None):  # noqa: ANN001
        query = select(func.count()).select_from(model)
        if where is not None:
            query = query.where(where)
        return int(await db.scalar(query) or 0)

    lines.append(_gauge("sia_identities", await count(Identity), help_text="Identity count"))
    lines.append(_gauge("sia_accounts", await count(Account), help_text="Account count"))
    lines.append(
        _gauge(
            "sia_uncorrelated_accounts",
            await count(Account, Account.identity_id.is_(None)),
            help_text="Accounts not linked to an identity",
        )
    )

    for status in ("pending", "running", "success", "failed", "cancelled"):
        value = await count(SyncRun, SyncRun.status == status)
        lines.append(
            _gauge(
                "sia_sync_runs",
                value,
                help_text="Sync runs in the last 24 hours by status",
                labels={"status": status},
            )
        )

    for status in ("pending", "sent", "failed", "cancelled", "skipped"):
        value = await count(EmailMessage, EmailMessage.status == status)
        lines.append(
            _gauge(
                "sia_outbox_messages",
                value,
                help_text="Outbox messages by status",
                labels={"status": status},
            )
        )

    open_reviews = int(
        await db.scalar(
            select(func.count())
            .select_from(CampaignItem)
            .join(Campaign, Campaign.id == CampaignItem.campaign_id)
            .where(Campaign.status == "active", CampaignItem.decision == "pending")
        )
        or 0
    )
    lines.append(
        _gauge("sia_open_review_items", open_reviews, help_text="Open campaign review items")
    )

    for status in ("pending_override", "pending", "approved", "rejected", "cancelled", "fulfilled"):
        value = await count(AccessRequest, AccessRequest.status == status)
        lines.append(
            _gauge(
                "sia_access_requests",
                value,
                help_text="Access requests by status",
                labels={"status": status},
            )
        )
    open_requests = await count(AccessRequest, AccessRequest.status.in_(OPEN_REQUEST_STATUSES))
    lines.append(_gauge("sia_open_requests", open_requests, help_text="Open access requests"))

    open_violations = await count(PolicyViolation, PolicyViolation.status == "open")
    lines.append(_gauge("sia_open_violations", open_violations, help_text="Open policy violations"))

    head_id = await db.scalar(select(func.max(AuditEntry.id)).select_from(AuditEntry)) or 0
    lines.append(
        _gauge("sia_audit_chain_head_id", head_id, help_text="Latest audit entry id (chain head)")
    )

    lines.append(
        _gauge(
            "sia_template_runs",
            await count(CampaignTemplateRun),
            help_text="Campaign template runs",
        )
    )
    lines.append(
        _gauge("sia_report_runs", await count(ReportRun), help_text="Scheduled report runs")
    )

    # Scheduler job last success age: seconds since the last run of each leased job.
    for name, stats in job_stats().items():
        last_run = stats.get("last_run_at")
        lines.append(
            _gauge(
                "sia_scheduler_job_last_run_age_seconds",
                0.0 if not last_run else _age_seconds(last_run),
                help_text="Seconds since a scheduler job last ran",
                labels={"job": name},
            )
        )

    lines.append(
        _gauge(
            "sia_build_info",
            1,
            help_text="Build information",
            labels={"version": get_version()},
        )
    )
    return lines


def _age_seconds(iso: str) -> float:
    from datetime import UTC, datetime

    try:
        when = datetime.fromisoformat(iso)
    except ValueError:
        return 0.0
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max(0.0, (datetime.now(UTC) - when).total_seconds())


def _request_metrics_lines() -> list[str]:
    lines = [
        "# HELP sia_http_requests_total HTTP requests by method, route and status class",
        "# TYPE sia_http_requests_total counter",
    ]
    with _lock:
        snapshot = list(_request_counts.items())
    for (method, route, status_class), value in sorted(snapshot):
        labels = _format_labels({"method": method, "route": route, "status_class": status_class})
        lines.append(f"sia_http_requests_total{labels} {value}")

    lines += [
        "# HELP sia_http_request_duration_seconds Request latency",
        "# TYPE sia_http_request_duration_seconds histogram",
    ]
    with _lock:
        latency_snapshot = [(k, dict(v)) for k, v in _request_latency.items()]
    for (method, route), entry in sorted(latency_snapshot):
        base = _format_labels({"method": method, "route": route})
        for index, bound in enumerate(_BUCKETS):
            bucket = entry["buckets"][index]
            lines.append(f'sia_http_request_duration_seconds_bucket{base} le="{bound}" {bucket}')
        lines.append(f'sia_http_request_duration_seconds_bucket{base} le="+Inf" {entry["count"]}')
        lines.append(f"sia_http_request_duration_seconds_count{base} {entry['count']}")
        lines.append(f"sia_http_request_duration_seconds_sum{base} {_format_value(entry['sum'])}")
    return lines


def _process_metrics_lines() -> list[str]:
    lines = [
        _gauge("sia_process_resident_memory_bytes", _process_rss_bytes(), help_text="Process RSS"),
        _gauge(
            "sia_process_uptime_seconds", time.monotonic() - _START_TIME, help_text="Process uptime"
        ),
    ]
    lines.append("# HELP python_gc_collections_total GC collections per generation")
    lines.append("# TYPE python_gc_collections_total counter")
    for generation, stats in enumerate(gc.get_stats()):
        lines.append(
            f'python_gc_collections_total{{generation="{generation}"}} {stats["collections"]}'
        )
    return lines


async def render(db: AsyncSession) -> str:
    """Full exposition: process metrics, request metrics and scrape-time gauges."""
    lines = _process_metrics_lines() + _request_metrics_lines() + await collect_gauges(db)
    return "\n".join(lines) + "\n"
