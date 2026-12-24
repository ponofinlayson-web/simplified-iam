"""Application settings endpoints (admin edit, auditor read)."""

from __future__ import annotations

import re
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.core.auth import AdminUser, ReadUser
from app.core.settings import get_settings
from app.core.version import get_version
from app.db import get_db
from app.schemas.system import SettingsIn, SettingsOut

router = APIRouter(prefix="/api/settings", tags=["settings"])

APP_VERSION = get_version()


def _mask_database_url(url: str) -> str:
    return re.sub(r"://([^:/]+):[^@]+@", r"://\1:***@", url)


def _settings_out() -> SettingsOut:
    settings = get_settings()
    return SettingsOut(
        app_name=settings.app_name,
        session_lifetime_minutes=settings.session_lifetime_minutes,
        scheduler_enabled=settings.scheduler_enabled,
        delete_guard_percent=settings.delete_guard_percent,
        max_login_attempts=settings.max_login_attempts,
        lockout_duration_minutes=settings.lockout_duration_minutes,
        env=settings.env,
        database_url_masked=_mask_database_url(settings.database_url),
        version=APP_VERSION,
    )


@router.get("", response_model=SettingsOut)
async def read_settings(
    _: ReadUser,
) -> SettingsOut:
    """Return the effective application settings."""
    return _settings_out()


@router.put("", response_model=SettingsOut)
async def update_settings(
    payload: SettingsIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> SettingsOut:
    """Update runtime settings (applies to the running process and is audited)."""
    settings = get_settings()
    before = _settings_out().model_dump()
    settings.app_name = payload.app_name
    settings.session_lifetime_minutes = payload.session_lifetime_minutes
    settings.scheduler_enabled = payload.scheduler_enabled
    settings.delete_guard_percent = payload.delete_guard_percent
    settings.max_login_attempts = payload.max_login_attempts
    settings.lockout_duration_minutes = payload.lockout_duration_minutes
    after = _settings_out().model_dump()
    changed = {
        key: {"before": before[key], "after": after[key]}
        for key in before
        if before[key] != after[key]
    }
    forwarded = request.headers.get("x-forwarded-for")
    await append_audit(
        db,
        actor=admin.username,
        action="settings.update",
        entity_type="settings",
        entity_id="app",
        details={"changes": changed},
        ip_address=forwarded.split(",")[0].strip() if forwarded else None,
    )
    await db.commit()
    return _settings_out()
