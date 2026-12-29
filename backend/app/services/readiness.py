"""Production-readiness checks for ``GET /api/settings/readiness``.

Each check returns ``{key, label, status, detail}`` where status is ``pass``, ``warn`` or
``fail``. ``fail`` means an operator must act (a production deployment is unsafe); ``warn`` means
it should be improved but is not blocking. The card on the Settings page renders these verbatim.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.secrets import plaintext_secret_count
from app.core.security import verify_password
from app.core.settings import DEFAULT_SECRET, get_settings
from app.models.scheduler import SchedulerLease
from app.models.user import User

_BACKUP_MANIFEST = "manifest.json"


def _item(key: str, label: str, status: str, detail: str) -> dict[str, str]:
    return {"key": key, "label": label, "status": status, "detail": detail}


async def _default_admin_password(db: AsyncSession) -> bool:
    """True when any admin user still has the password ``admin``."""
    rows = (
        (await db.execute(select(User.password_hash).where(User.role == "admin"))).scalars().all()
    )
    return any(verify_password("admin", hashed) for hashed in rows if hashed)


async def _scheduler_holders(db: AsyncSession) -> int:
    holders = (
        (await db.execute(select(SchedulerLease.holder).where(SchedulerLease.holder.is_not(None))))
        .scalars()
        .all()
    )
    return len({holder for holder in holders if holder})


def _last_backup_age(data_dir: Path) -> timedelta | None:
    manifest = data_dir / _BACKUP_MANIFEST
    if not manifest.exists():
        return None
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
        stamp = data.get("created_at")
        if not stamp:
            return None
        return datetime.now(UTC) - datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except (OSError, ValueError, json.JSONDecodeError):
        return None


async def collect_readiness(db: AsyncSession, request) -> list[dict[str, Any]]:  # noqa: ANN001
    """Build the readiness list for the given request (https detection needs the request)."""
    settings = get_settings()
    items: list[dict[str, Any]] = []

    if settings.secret_key == DEFAULT_SECRET:
        secret_status = "fail" if settings.is_production else "warn"
        secret_detail = "SIA_SECRET_KEY is the built-in default"
    else:
        secret_status = "pass"
        secret_detail = "a non-default SIA_SECRET_KEY is configured"
    items.append(_item("secret_key", "Secret key set", secret_status, secret_detail))

    plaintext = await plaintext_secret_count(db)
    items.append(
        _item(
            "secrets_encrypted",
            "Secrets encrypted at rest",
            "pass" if plaintext == 0 else "warn",
            "no plaintext secret rows"
            if plaintext == 0
            else f"{plaintext} plaintext secret row(s)",
        )
    )

    items.append(
        _item(
            "production_env",
            "Production mode",
            "pass" if settings.is_production else "warn",
            f"SIA_ENV={settings.env}",
        )
    )

    is_postgres = settings.database_url.startswith("postgresql")
    items.append(
        _item(
            "postgres_database",
            "Postgres database",
            "pass" if is_postgres else "warn",
            "Postgres" if is_postgres else "SQLite (small-team deployment)",
        )
    )

    default_admin = await _default_admin_password(db)
    admin_status = (
        "fail"
        if default_admin and settings.is_production
        else ("warn" if default_admin else "pass")
    )
    items.append(
        _item(
            "admin_password",
            "Admin password not default",
            admin_status,
            "an admin still uses 'admin'"
            if default_admin
            else "no admin uses the default password",
        )
    )

    items.append(
        _item(
            "private_urls_disabled",
            "Private URLs disabled",
            "warn" if settings.allow_private_urls else "pass",
            "SIA_ALLOW_PRIVATE_URLS=true"
            if settings.allow_private_urls
            else "private URLs are blocked",
        )
    )

    items.append(
        _item(
            "ldap_plaintext_off",
            "LDAP plaintext off",
            "warn" if settings.ldap_allow_plaintext else "pass",
            "plaintext LDAP is allowed"
            if settings.ldap_allow_plaintext
            else "plaintext LDAP is rejected",
        )
    )

    holders = await _scheduler_holders(db)
    if holders == 0:
        scheduler_status, scheduler_detail = "warn", "no scheduler lease seen yet"
    elif holders > 1:
        scheduler_status, scheduler_detail = "warn", f"{holders} scheduler holders seen"
    else:
        scheduler_status, scheduler_detail = "pass", "one scheduler holder"
    items.append(_item("scheduler_single", "Single scheduler", scheduler_status, scheduler_detail))

    items.append(
        _item(
            "metrics_token",
            "Metrics token set",
            "pass" if settings.metrics_token else ("warn" if settings.is_production else "pass"),
            "a bearer token protects /metrics"
            if settings.metrics_token
            else "no SIA_METRICS_TOKEN",
        )
    )

    items.append(
        _item(
            "hsts_on",
            "HSTS enabled",
            "pass" if settings.hsts_on else "warn",
            "Strict-Transport-Security is on" if settings.hsts_on else "HSTS is off",
        )
    )

    secure = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    items.append(
        _item(
            "https",
            "Request is HTTPS",
            "pass" if secure else "warn",
            "served over HTTPS" if secure else "served over HTTP",
        )
    )

    backup_age = _last_backup_age(settings.data_dir)
    if backup_age is None:
        backup_status, backup_detail = "warn", "no backup manifest found"
    elif backup_age > timedelta(days=7):
        backup_status, backup_detail = "warn", f"last backup is {backup_age.days} days old"
    else:
        backup_status, backup_detail = "pass", "backup is less than 7 days old"
    items.append(_item("last_backup", "Recent backup", backup_status, backup_detail))

    return items
