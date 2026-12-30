"""UI settings endpoints: the instance-wide time zone / language defaults."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.core.auth import AdminUser, CurrentUser
from app.db import get_db
from app.models.ui_settings import UiSettings
from app.schemas.ui import UiSettingsIn, UiSettingsOut

router = APIRouter(prefix="/api/ui-settings", tags=["ui-settings"])


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    return (
        forwarded.split(",")[0].strip()
        if forwarded
        else (request.client.host if request.client else "unknown")
    )


async def _singleton(db: AsyncSession) -> UiSettings:
    row = await db.get(UiSettings, 1)
    if row is None:
        row = UiSettings(id=1)
        db.add(row)
        await db.flush()
    return row


@router.get("", response_model=UiSettingsOut)
async def read_ui_settings(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: CurrentUser,
) -> UiSettingsOut:
    """The instance-wide UI defaults (any authenticated user reads them)."""
    return UiSettingsOut.model_validate(await _singleton(db))


@router.put("", response_model=UiSettingsOut)
async def update_ui_settings(
    payload: UiSettingsIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> UiSettingsOut:
    """Update the instance-wide UI defaults (admin only, audited)."""
    row = await _singleton(db)
    before = {"default_timezone": row.default_timezone, "default_language": row.default_language}
    row.default_timezone = payload.default_timezone
    row.default_language = payload.default_language
    await append_audit(
        db,
        actor=admin.username,
        action="ui_settings.update",
        entity_type="ui_settings",
        entity_id="app",
        details={
            "changes": {
                key: {"before": before[key], "after": getattr(row, key)}
                for key in before
                if before[key] != getattr(row, key)
            }
        },
        ip_address=_client_ip(request),
    )
    await db.commit()
    await db.refresh(row)
    return UiSettingsOut.model_validate(row)
