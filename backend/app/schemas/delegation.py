"""Approver delegation schemas (Phase N)."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class DelegationCreateIn(BaseModel):
    """Create a delegation (self, or for any identity as admin)."""

    delegate_identity_id: int
    delegator_identity_id: int | None = None
    starts_at: datetime
    ends_at: datetime
    reason: str = Field(min_length=1, max_length=4000)


class DelegationOut(BaseModel):
    id: int
    delegator_identity_id: int
    delegator_name: str | None = None
    delegate_identity_id: int
    delegate_name: str | None = None
    starts_at: datetime
    ends_at: datetime
    reason: str
    status: str
    cancelled_by: str | None = None
    cancelled_at: datetime | None = None
    created_by: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class DelegationList(BaseModel):
    items: list[DelegationOut]
    total: int
