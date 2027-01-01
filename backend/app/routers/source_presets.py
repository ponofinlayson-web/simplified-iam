"""``GET /api/sources/presets``: the shipped connector presets for the source wizard."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel

from app.core.auth import AdminUser
from app.services.connector_presets import all_presets

router = APIRouter(prefix="/api/sources", tags=["sources"])


class PresetOut(BaseModel):
    """One preset: metadata plus the config the wizard pre-fills."""

    code: str
    label: str
    source_type: str
    vendor: str | None = None
    description: str | None = None
    notes: list[str] = []
    config: dict[str, Any]
    correlation_config: list[dict[str, Any]] | None = None
    identity_profile: dict[str, Any] | None = None
    is_authoritative: bool | None = None


class PresetList(BaseModel):
    items: list[PresetOut]
    total: int


@router.get("/presets", response_model=PresetList)
async def list_presets(_: AdminUser) -> PresetList:
    """List the shipped presets: HR feed, Workday RaaS, SAP SuccessFactors, and vendor CSVs.

    Admin only: presets exist to pre-fill the wizard, which only admins may use. They carry no
    secrets (every credential is left for the operator to enter) and the list is read-only, so
    no audit entry is written.
    """
    items = [PresetOut(**preset) for preset in all_presets()]
    return PresetList(items=items, total=len(items))
