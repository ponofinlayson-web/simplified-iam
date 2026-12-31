"""Phase M schemas: business roles, birthright results, co-occurrence suggestions."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

_OPS = {"eq", "ne", "contains", "starts_with", "ends_with", "in", "exists"}


class BusinessRoleCreate(BaseModel):
    """Create payload for a business role."""

    name: str = Field(min_length=1, max_length=255)
    description: str | None = None
    owner_identity_id: int | None = None
    is_active: bool = True
    birthright_enabled: bool = False
    membership_rule: dict[str, Any] | None = None
    access_profile_ids: list[int] = Field(default_factory=list)

    @field_validator("membership_rule")
    @classmethod
    def _validate_rule(cls, rule: dict[str, Any] | None) -> dict[str, Any] | None:
        if rule is None or not rule:
            return rule
        allowed_keys = {"all", "any"}
        unknown = set(rule) - allowed_keys
        if unknown:
            raise ValueError(f"membership_rule keys must be all/any, got {sorted(unknown)}")
        for key, conditions in rule.items():
            if not isinstance(conditions, list):
                raise ValueError(f"membership_rule.{key} must be a list of conditions")
            for cond in conditions:
                if not isinstance(cond, dict) or "attribute" not in cond:
                    raise ValueError("each condition needs an 'attribute'")
                if cond.get("op", "eq") not in _OPS:
                    raise ValueError(f"unknown operator {cond.get('op')!r}")
                if cond.get("op") == "in" and not isinstance(cond.get("value"), list):
                    raise ValueError("the 'in' operator needs a list value")
        return rule


class BusinessRoleUpdate(BaseModel):
    """Partial update payload for a business role."""

    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    owner_identity_id: int | None = None
    is_active: bool | None = None
    birthright_enabled: bool | None = None
    membership_rule: dict[str, Any] | None = None
    access_profile_ids: list[int] | None = None

    @field_validator("membership_rule")
    @classmethod
    def _validate_rule(cls, rule: dict[str, Any] | None) -> dict[str, Any] | None:
        if rule is None or not rule:
            return rule
        return BusinessRoleCreate._validate_rule(rule)  # type: ignore[return-value]


class BusinessRoleMemberIn(BaseModel):
    """Add/remove a manual member."""

    identity_id: int


class BusinessRoleProfileOut(BaseModel):
    """A bundled access profile as rendered on a role."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    source_id: int


class BusinessRoleMemberOut(BaseModel):
    """A member as rendered on a role, with its membership provenance."""

    id: int
    username: str
    display_name: str | None = None
    email: str | None = None
    lifecycle_state: str
    source: Literal["rule", "manual"]


class BusinessRoleOut(BaseModel):
    """Business role representation."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str | None = None
    owner_identity_id: int | None = None
    is_active: bool
    birthright_enabled: bool
    membership_rule: dict[str, Any] | None = None
    access_profiles: list[BusinessRoleProfileOut] = Field(default_factory=list)
    members: list[BusinessRoleMemberOut] = Field(default_factory=list)
    member_count: int = 0


class BirthrightResultOut(BaseModel):
    """Counts of requests created by a birthright sweep."""

    auto_approved: int = 0
    routed: int = 0
    skipped: int = 0


class CooccurrenceSuggestionOut(BaseModel):
    """A suggested bundle of access profiles that frequently co-occur."""

    name: str
    access_profile_ids: list[int]
    profile_names: list[str]
    shared_holder_count: int
