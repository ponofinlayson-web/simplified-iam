"""Phase M schemas: role certification."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import NaiveUTC


class RoleCertificationCreate(BaseModel):
    """Create payload for a role certification."""

    business_role_id: int
    name: str = Field(min_length=1, max_length=255)
    description: str | None = None
    reviewer_identity_id: int | None = None
    due_at: NaiveUTC | None = None


class RoleCertificationDecide(BaseModel):
    """One member's certification decision."""

    decision: Literal["keep", "remove"]
    comment: str | None = None


class RoleCertificationItemOut(BaseModel):
    """A member's certification item."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    identity_id: int
    decision: str
    comment: str | None = None
    decided_at: datetime | None = None
    decided_by: str | None = None
    identity_display_name: str | None = None
    identity_username: str


class RoleCertificationOut(BaseModel):
    """Role certification representation."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    business_role_id: int
    name: str
    description: str | None = None
    status: str
    reviewer_identity_id: int | None = None
    due_at: datetime | None = None
    created_by: str | None = None
    completed_at: datetime | None = None
    total: int = 0
    pending: int = 0
    kept: int = 0
    removed: int = 0
    items: list[RoleCertificationItemOut] = Field(default_factory=list)
