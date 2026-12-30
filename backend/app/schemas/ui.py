"""Pydantic contracts for Phase U: search, saved views, bulk actions, UI settings."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

# ---------------------------------------------------------------------------------------------
# Global search
# ---------------------------------------------------------------------------------------------


class SearchItem(BaseModel):
    """One search result the UI renders directly."""

    type: str
    label: str
    href: str
    id: int | str


class SearchOut(BaseModel):
    """Grouped search results, one list per entity group (each capped)."""

    identities: list[SearchItem] = Field(default_factory=list)
    accounts: list[SearchItem] = Field(default_factory=list)
    entitlements: list[SearchItem] = Field(default_factory=list)
    sources: list[SearchItem] = Field(default_factory=list)
    access_profiles: list[SearchItem] = Field(default_factory=list)
    campaigns: list[SearchItem] = Field(default_factory=list)
    catalog_roles: list[SearchItem] = Field(default_factory=list)
    requests: list[SearchItem] = Field(default_factory=list)


# ---------------------------------------------------------------------------------------------
# Saved views
# ---------------------------------------------------------------------------------------------


class SavedViewIn(BaseModel):
    """Create payload for a saved view."""

    page: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=120)
    filters: dict[str, Any] = Field(default_factory=dict)
    columns: list[str] = Field(default_factory=list)
    sort: dict[str, Any] | None = None
    is_default: bool = False


class SavedViewUpdate(BaseModel):
    """Rename and/or set-as-default."""

    name: str | None = Field(default=None, min_length=1, max_length=120)
    is_default: bool | None = None


class SavedViewOut(BaseModel):
    """Saved view representation."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    page: str
    name: str
    filters: dict[str, Any]
    columns: list[str]
    sort: dict[str, Any] | None = None
    is_default: bool
    created_at: datetime | None = None
    updated_at: datetime | None = None


# ---------------------------------------------------------------------------------------------
# UI settings (time zone / language defaults)
# ---------------------------------------------------------------------------------------------


class UiSettingsOut(BaseModel):
    """Instance-wide UI defaults."""

    model_config = ConfigDict(from_attributes=True)

    default_timezone: str
    default_language: str


class UiSettingsIn(BaseModel):
    """Edit the instance-wide UI defaults."""

    default_timezone: str = Field(min_length=1, max_length=64)
    default_language: str = Field(min_length=1, max_length=16)


# ---------------------------------------------------------------------------------------------
# Bulk actions (non-atomic, per-item results — Phase N's shape)
# ---------------------------------------------------------------------------------------------


class BulkItemFailed(BaseModel):
    """One failed item (id + reason)."""

    id: int
    detail: str


class BulkResult(BaseModel):
    """The per-item result of a bulk write."""

    done: list[int] = Field(default_factory=list)
    failed: list[BulkItemFailed] = Field(default_factory=list)


class IdentityBulkStateIn(BaseModel):
    """Bulk enable/disable identities."""

    ids: list[int] = Field(min_length=1)
    active: bool


class RequestBulkCancelIn(BaseModel):
    """Bulk cancel access requests."""

    ids: list[int] = Field(min_length=1)
    comment: str | None = None
