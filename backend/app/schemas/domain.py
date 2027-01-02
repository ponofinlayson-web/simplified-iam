"""Pydantic contracts for identities, entitlements, access profiles, sync and audit."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models.identity import LIFECYCLE_STATES
from app.models.identity_profile import AUTH_MODES
from app.schemas.catalog import CatalogLinkSummary


class IdentityBase(BaseModel):
    """Editable identity fields."""

    username: str = Field(min_length=1, max_length=255)
    email: str | None = Field(default=None, max_length=255)
    display_name: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    manager_identity_id: int | None = None
    department: str | None = None
    title: str | None = None
    location: str | None = None
    lifecycle_state: str = Field(
        default="active", pattern=r"^(active|inactive|leave|prehire|terminated)$"
    )
    identity_profile_id: int | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)
    is_active: bool = True

    def normalized_state(self) -> str:
        return self.lifecycle_state if self.lifecycle_state in LIFECYCLE_STATES else "active"


class IdentityCreate(IdentityBase):
    """Create payload for an identity."""


class IdentityUpdate(BaseModel):
    """Partial update payload for an identity."""

    username: str | None = Field(default=None, min_length=1, max_length=255)
    email: str | None = None
    display_name: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    manager_identity_id: int | None = None
    department: str | None = None
    title: str | None = None
    location: str | None = None
    lifecycle_state: str | None = Field(
        default=None, pattern=r"^(active|inactive|leave|prehire|terminated)$"
    )
    identity_profile_id: int | None = None
    # Phase H: only the manager can be locked; the lock is cleared by the unlock action.
    manager_locked: bool | None = None
    attributes: dict[str, Any] | None = None
    is_active: bool | None = None
    # Phase I: a manual flag. Sync never overwrites it; the risk engine reads it.
    account_type: str | None = Field(default=None, pattern=r"^(person|service)$")


class IdentityOut(BaseModel):
    """Identity representation."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    email: str | None
    display_name: str | None
    first_name: str | None
    last_name: str | None
    manager_identity_id: int | None
    department: str | None
    title: str | None
    location: str | None
    lifecycle_state: str
    identity_profile_id: int | None
    attributes: dict[str, Any]
    is_active: bool
    created_at: datetime | None = None
    updated_at: datetime | None = None
    account_count: int = 0
    # Phase H provenance: which authoritative source supplies this identity's attributes.
    attribute_source_id: int | None = None
    attribute_source_name: str | None = None
    manager_locked: bool = False
    # Phase I: account type and the cached risk score / level (recomputed by the risk engine).
    account_type: str | None = None
    risk_score: int = 0
    risk_level: str = "none"
    risk_evaluated_at: datetime | None = None


class IdentityList(BaseModel):
    """Paginated identity list."""

    items: list[IdentityOut]
    total: int


class AccountSummary(BaseModel):
    """Account shown on the identity detail page."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    source_id: int
    native_id: str
    account_name: str | None
    display_name: str | None
    email: str | None
    is_active: bool


class IdentityProfileBase(BaseModel):
    """Editable identity-profile fields."""

    name: str = Field(min_length=1, max_length=255)
    source_id: int
    priority: int = 10
    auth_mode: str = Field(default="local", pattern=r"^(local|ldap|entra_oidc)$")
    auth_source_id: int | None = None
    pta_username_attr: str | None = Field(default=None, max_length=255)
    attribute_mappings: list[dict[str, Any]] = Field(default_factory=list)
    is_active: bool = True

    def normalized_auth_mode(self) -> str:
        return self.auth_mode if self.auth_mode in AUTH_MODES else "local"


class IdentityProfileCreate(IdentityProfileBase):
    """Create payload for an identity profile."""


class IdentityProfileUpdate(BaseModel):
    """Partial update payload for an identity profile."""

    name: str | None = None
    priority: int | None = None
    auth_mode: str | None = Field(default=None, pattern=r"^(local|ldap|entra_oidc)$")
    auth_source_id: int | None = None
    pta_username_attr: str | None = Field(default=None, max_length=255)
    attribute_mappings: list[dict[str, Any]] | None = None
    is_active: bool | None = None


class IdentityProfileOut(BaseModel):
    """Identity profile representation."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    source_id: int
    priority: int
    auth_mode: str
    auth_source_id: int | None
    pta_username_attr: str | None
    attribute_mappings: list[dict[str, Any]]
    is_active: bool
    identity_count: int = 0


class EntitlementBase(BaseModel):
    """Editable entitlement fields."""

    name: str = Field(min_length=1, max_length=255)
    display_name: str | None = None
    description: str | None = None
    entitlement_type: str = Field(
        default="group", pattern=r"^(group|role|permission|app_role|license)$"
    )
    is_privileged: bool = False
    attributes: dict[str, Any] = Field(default_factory=dict)


class EntitlementUpdate(BaseModel):
    """Partial update payload for an entitlement."""

    display_name: str | None = None
    description: str | None = None
    entitlement_type: str | None = Field(
        default=None, pattern=r"^(group|role|permission|app_role|license)$"
    )
    is_privileged: bool | None = None
    # Phase P: designated owner (the entitlement_owner stage's reviewer); null clears it.
    owner_identity_id: int | None = Field(default=None, ge=1)
    owner_locked: bool | None = None


class EntitlementOut(BaseModel):
    """Entitlement representation."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    source_id: int
    name: str
    display_name: str | None
    description: str | None
    entitlement_type: str
    is_privileged: bool
    attributes: dict[str, Any]
    holder_count: int = 0
    # Phase F2: the flag as it counts now. False while the privilege rests only on a link to a
    # role of a disabled vendor (or a retired role); ``is_privileged`` keeps the stored flag.
    effective_privileged: bool | None = None
    # Phase F: where the flag came from and the linked catalog role (or null).
    privileged_source: Literal["catalog", "entitlement"] = "entitlement"
    catalog: CatalogLinkSummary | None = None
    # Phase P: a designated owner identity (used by entitlement_owner certification stages).
    owner_identity_id: int | None = None
    owner_locked: bool = False


class EntitlementList(BaseModel):
    """Paginated entitlement list."""

    items: list[EntitlementOut]
    total: int


class Holder(BaseModel):
    """Holder of an entitlement."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    native_id: str
    account_name: str | None
    display_name: str | None
    email: str | None
    identity_id: int | None


class WhoHasEntry(BaseModel):
    """Phase P: one answer row of "who has this access?".

    ``via`` is ``direct`` (account grant), ``profile`` (assigned access profile) or ``role``
    (a granted access request whose profile includes the entitlement). Exactly one of
    ``account_id`` / ``profile_id`` / ``request_id`` identifies the grant channel.
    """

    identity_id: int
    username: str
    display_name: str | None = None
    email: str | None = None
    lifecycle_state: str
    via: str
    account_id: int | None = None
    account_name: str | None = None
    profile_id: int | None = None
    profile_name: str | None = None
    request_id: int | None = None
    granted_at: datetime | None = None


class AccessProfileBase(BaseModel):
    """Editable access-profile fields."""

    name: str = Field(min_length=1, max_length=255)
    description: str | None = None
    source_id: int
    owner_identity_id: int | None = None
    is_active: bool = True
    entitlement_ids: list[int] = Field(default_factory=list)
    # Phase H run 2: request settings. ``approval_route = None`` inherits the default route.
    requestable: bool = True
    approval_route: list[str] | None = None
    route_other_identity_id: int | None = None
    reminder_policy: dict[str, Any] | None = None


class AccessProfileCreate(AccessProfileBase):
    """Create payload for an access profile."""

    identity_ids: list[int] = Field(default_factory=list)


class AccessProfileUpdate(BaseModel):
    """Partial update payload for an access profile."""

    name: str | None = None
    description: str | None = None
    owner_identity_id: int | None = None
    is_active: bool | None = None
    entitlement_ids: list[int] | None = None
    identity_ids: list[int] | None = None
    requestable: bool | None = None
    approval_route: list[str] | None = None
    route_other_identity_id: int | None = None
    reminder_policy: dict[str, Any] | None = None


class AccessProfileOut(BaseModel):
    """Access profile representation."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str | None
    source_id: int
    owner_identity_id: int | None
    is_active: bool
    entitlements: list[dict[str, Any]] = Field(default_factory=list)
    holder_count: int = 0
    source_name: str | None = None
    # Phase F: catalog roles that make this profile privileged (count + role names).
    privileged_via_catalog: list[CatalogLinkSummary] = Field(default_factory=list)
    # Phase H run 2: request settings.
    requestable: bool = True
    approval_route: list[str] | None = None
    route_other_identity_id: int | None = None
    reminder_policy: dict[str, Any] | None = None
    # Phase I: SoD warnings returned by the assign endpoint (``warn`` policies).
    warnings: list[dict[str, Any]] = Field(default_factory=list)


class AssignIn(BaseModel):
    """Assign / unassign payload for an access profile."""

    identity_id: int


class ProfileHolder(BaseModel):
    """Identity holding an access profile."""

    id: int
    username: str
    display_name: str | None = None
    email: str | None = None
    lifecycle_state: str


class SyncRunOut(BaseModel):
    """Sync run representation."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    source_id: int
    status: str
    trigger: str
    started_at: datetime | None
    finished_at: datetime | None
    stats: dict[str, Any]
    error: str | None
    logs: list[str]
    created_at: datetime | None


class SyncRunList(BaseModel):
    """Paginated sync run list."""

    items: list[SyncRunOut]
    total: int


class AuditEntryOut(BaseModel):
    """Audit entry representation."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    actor: str
    action: str
    entity_type: str
    entity_id: str
    details: dict[str, Any]
    ip_address: str | None
    created_at: datetime | None
    prev_hash: str
    hash: str


class AuditList(BaseModel):
    """Paginated audit list."""

    items: list[AuditEntryOut]
    total: int


class AuditVerify(BaseModel):
    """Result of walking the audit hash chain."""

    ok: bool
    checked: int
    first_bad_id: int | None = None
