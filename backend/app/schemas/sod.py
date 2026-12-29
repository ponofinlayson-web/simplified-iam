"""Phase I: separation-of-duties policies, violations and the preventive-check shapes."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.sod import MEMBER_TYPES
from app.schemas.common import NaiveUTC

PolicySeverity = Literal["medium", "high"]
PolicyEnforcement = Literal["block", "warn"]
ViolationStatus = Literal["open", "acknowledged", "resolved"]


class SideMemberIn(BaseModel):
    """One member of a policy side."""

    type: str
    entitlement_id: int | None = None
    access_profile_id: int | None = None
    catalog_key: str | None = Field(default=None, max_length=255)
    # A custom catalog role has no connector key; it is referenced by its id.
    catalog_role_id: int | None = None
    label: str | None = Field(default=None, max_length=255)

    @model_validator(mode="after")
    def _ref(self) -> SideMemberIn:
        if self.type not in MEMBER_TYPES:
            raise ValueError(f"type must be one of {MEMBER_TYPES}")
        refs = {
            "entitlement": self.entitlement_id is not None,
            "access_profile": self.access_profile_id is not None,
            "catalog_role": bool(
                (self.catalog_key and "/" in self.catalog_key) or self.catalog_role_id is not None
            ),
        }
        if not refs[self.type]:
            raise ValueError(f"a {self.type} member needs its reference")
        return self


class SodPolicyBase(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=4000)
    severity: PolicySeverity = "medium"
    enforcement: PolicyEnforcement = "block"
    is_active: bool = True
    owner_identity_id: int | None = None
    side_a: list[SideMemberIn] = Field(min_length=1)
    side_b: list[SideMemberIn] = Field(min_length=1)
    source_scope: list[int] | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("name must not be blank")
        return text


class SodPolicyCreate(SodPolicyBase):
    pass


class SodPolicyUpdate(BaseModel):
    """Partial update; a ``None`` field keeps its stored value (``is_example`` is read-only)."""

    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    severity: PolicySeverity | None = None
    enforcement: PolicyEnforcement | None = None
    is_active: bool | None = None
    owner_identity_id: int | None = None
    side_a: list[SideMemberIn] | None = None
    side_b: list[SideMemberIn] | None = None
    source_scope: list[int] | None = None


class SideMemberOut(BaseModel):
    type: str
    ref: str
    label: str
    entitlement_id: int | None = None
    access_profile_id: int | None = None
    catalog_key: str | None = None
    catalog_role_id: int | None = None
    # Resolved on read: whether the member still means at least one entitlement.
    found: bool = True
    entitlement_count: int = 0


class SodPolicyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str | None
    severity: str
    enforcement: str
    is_active: bool
    owner_identity_id: int | None = None
    owner_name: str | None = None
    side_a: list[SideMemberOut]
    side_b: list[SideMemberOut]
    source_scope: list[int] | None = None
    is_example: bool = False
    created_by: str | None = None
    last_evaluated_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    open_violations: int = 0
    acknowledged_violations: int = 0
    violation_counts: dict[str, int] = Field(default_factory=dict)


class SodPolicyList(BaseModel):
    items: list[SodPolicyOut]
    total: int


class ViolationEvidence(BaseModel):
    side_a: list[dict[str, Any]] = Field(default_factory=list)
    side_b: list[dict[str, Any]] = Field(default_factory=list)


class ViolationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    policy_id: int
    policy_name: str | None = None
    policy_enforcement: str | None = None
    identity_id: int
    identity_name: str | None = None
    identity_email: str | None = None
    department: str | None = None
    evidence: ViolationEvidence
    severity: str
    status: str
    ack_note: str | None = None
    ack_by: str | None = None
    ack_at: datetime | None = None
    ack_until: datetime | None = None
    first_seen_at: datetime | None = None
    last_seen_at: datetime | None = None
    resolved_at: datetime | None = None


class ViolationList(BaseModel):
    items: list[ViolationOut]
    total: int
    counts: dict[str, int] = Field(default_factory=dict)


class ViolationAckIn(BaseModel):
    ids: list[int] = Field(min_length=1)
    note: str = Field(min_length=1, max_length=4000)
    until: NaiveUTC | None = None


class ViolationReopenIn(BaseModel):
    ids: list[int] = Field(min_length=1)
    reason: str | None = Field(default=None, max_length=4000)


class SodEvaluateIn(BaseModel):
    policy_ids: list[int] | None = None
    identity_ids: list[int] | None = None


class SodEvaluateOut(BaseModel):
    policies_evaluated: int
    violations_opened: int
    violations_updated: int
    violations_resolved: int
    identity_count: int


class PolicyExampleOut(BaseModel):
    """A shipped example policy (from ``starter-sod.json``), shown with its rationale."""

    name: str
    description: str | None = None
    rationale: str | None = None
    severity: str
    enforcement: str
    side_a: list[dict[str, Any]]
    side_b: list[dict[str, Any]]
    active_policy_id: int | None = None


class PolicyExampleList(BaseModel):
    items: list[PolicyExampleOut]
    total: int
