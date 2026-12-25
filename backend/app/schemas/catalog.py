"""Pydantic contracts for the SaaS role catalog: shipped data validation and API payloads."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.catalog import CatalogRole

CatalogTier = Literal["owner", "admin", "member", "other"]
# ``custom`` is a tenant's own decision for a role it created inside a vendor (Phase F2).
PrivilegedBasis = Literal["vendor_marked", "sensitive_action", "curated", "custom"]
DESCRIPTION_LICENSES = ("cc-by-4.0", "summary")
ROLE_CATEGORIES = (
    "Identity",
    "Security",
    "Application",
    "Collaboration",
    "Compliance",
    "Devices",
    "Data",
    "Other",
)
ROLE_ORIGINS = ("native", "custom")


class CatalogRoleData(BaseModel):
    """One role as shipped in a vendor JSON file (validated before it is loaded)."""

    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=255)
    description: str = Field(min_length=1)
    summary: str | None = None
    category: str = Field(default="Other", min_length=1, max_length=64)
    tier: CatalogTier = "other"
    privileged: bool | None = None
    privileged_basis: PrivilegedBasis | None = None
    privileged_detail: str | None = None
    rationale: str | None = None
    is_default: bool = False
    source_url: str = Field(min_length=1, pattern=r"^https?://")
    attributes: dict[str, Any] = Field(default_factory=dict)
    actions: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _basis_rules(self) -> CatalogRoleData:
        # ``privileged`` may be null only when the loader computes it from the actions; a
        # curated decision (true or false) always carries the vendor sentence that justifies it.
        if self.privileged_basis == "curated" and not (self.rationale or "").strip():
            raise ValueError(f"curated role {self.name!r} needs a rationale")
        if self.privileged is True and not self.privileged_basis:
            raise ValueError(f"privileged role {self.name!r} needs a privileged_basis")
        return self


class CatalogVendorData(BaseModel):
    """One vendor file as shipped."""

    model_config = ConfigDict(extra="forbid")

    schema_version: int = 1
    code: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9][a-z0-9-]*$")
    vendor: str = Field(min_length=1, max_length=120)
    product: str = Field(min_length=1, max_length=120)
    docs_url: str = Field(min_length=1, pattern=r"^https?://")
    description_license: str
    license_note: str = ""
    reviewed_at: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    enabled_by_default: bool = True
    roles: list[CatalogRoleData] = Field(min_length=1)

    @model_validator(mode="after")
    def _file_rules(self) -> CatalogVendorData:
        if self.description_license not in DESCRIPTION_LICENSES:
            raise ValueError(
                f"description_license must be one of {DESCRIPTION_LICENSES}, "
                f"got {self.description_license!r}"
            )
        if self.description_license == "cc-by-4.0" and not self.license_note.strip():
            raise ValueError(f"vendor {self.code!r} quotes verbatim text and must attribute it")
        keys = [role.key for role in self.roles]
        duplicates = sorted({key for key in keys if keys.count(key) > 1})
        if duplicates:
            raise ValueError(f"duplicate role keys in {self.code!r}: {duplicates}")
        return self


class CatalogVendorOut(BaseModel):
    """Vendor card in the catalog page."""

    model_config = ConfigDict(from_attributes=True)

    code: str
    vendor: str
    product: str
    role_count: int
    privileged_count: int
    description_license: str
    reviewed_at: str
    docs_url: str
    enabled: bool = True


class CatalogVendorToggleIn(BaseModel):
    """Enable or disable a vendor."""

    enabled: bool


class CatalogVendorToggleOut(BaseModel):
    """Result of a vendor toggle: the vendor card plus what the toggle did."""

    vendor: CatalogVendorOut
    result: dict[str, Any]


class CatalogRoleList(BaseModel):
    """Role row in the catalog table."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    vendor_code: str
    name: str
    category: str
    tier: CatalogTier
    privileged: bool
    privileged_basis: PrivilegedBasis | None
    is_default: bool
    linked_count: int = 0
    vendor: str | None = None
    product: str | None = None
    reviewed_at: str | None = None
    docs_url: str | None = None
    origin: str = "native"

    @classmethod
    def from_role(
        cls,
        role: CatalogRole,
        *,
        vendor: CatalogVendorOut | None = None,
        privileged: bool,
        linked_count: int = 0,
    ) -> CatalogRoleList:
        return cls(
            id=role.id,
            vendor_code=role.vendor_code,
            name=role.name,
            category=role.category,
            tier=role.tier,  # type: ignore[arg-type]
            privileged=privileged,
            privileged_basis=role.privileged_basis,  # type: ignore[arg-type]
            is_default=role.is_default,
            linked_count=linked_count,
            vendor=vendor.vendor if vendor else None,
            product=vendor.product if vendor else None,
            reviewed_at=vendor.reviewed_at if vendor else None,
            docs_url=vendor.docs_url if vendor else None,
            origin=role.origin or "native",
        )


class CatalogCustomRoleIn(BaseModel):
    """Payload for creating or replacing a custom role inside a vendor.

    ``key`` is optional on create (derived from the name) and required to change on update.
    A privileged role must say why: ``privileged_detail`` (shown next to the flag) or
    ``rationale`` (the stored justification) is required, so the classification stays explainable.
    """

    model_config = ConfigDict(extra="forbid")

    key: str | None = Field(
        default=None, min_length=1, max_length=128, pattern=r"^[a-z0-9][a-z0-9-]*$"
    )
    name: str = Field(min_length=1, max_length=255)
    description: str = Field(min_length=1, max_length=4000)
    summary: str | None = Field(default=None, max_length=255)
    category: str = Field(default="Other", min_length=1, max_length=64)
    tier: CatalogTier = "other"
    privileged: bool = False
    privileged_detail: str | None = Field(default=None, max_length=2000)
    rationale: str | None = Field(default=None, max_length=2000)
    is_default: bool = False
    source_url: str | None = Field(default=None, max_length=1024, pattern=r"^https?://")
    attributes: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _privileged_needs_reason(self) -> CatalogCustomRoleIn:
        if self.privileged and not (
            (self.privileged_detail or "").strip() or (self.rationale or "").strip()
        ):
            raise ValueError("a privileged custom role needs privileged_detail or rationale")
        if not self.privileged:
            # A non-privileged role carries no privileged evidence (the flag would be unexplained).
            self.privileged_detail = None
            self.rationale = None
        return self


class CatalogRoleOverrideOut(BaseModel):
    """Tenant override on a catalog role."""

    model_config = ConfigDict(from_attributes=True)

    privileged: bool | None
    notes: str | None
    updated_by: str | None
    updated_at: Any = None


class LinkedEntitlement(BaseModel):
    """Entitlement linked to a catalog role."""

    id: int
    name: str
    source_id: int
    source_name: str | None
    is_privileged: bool
    link_method: str
    confidence: float
    dismissed: bool


class CatalogRoleDetail(CatalogRoleList):
    """Full role record with actions, override and linked entitlements."""

    key: str
    description: str
    summary: str | None
    privileged_detail: str | None
    rationale: str | None
    source_url: str
    attributes: dict[str, Any]
    actions: list[str]
    retired: bool
    override: CatalogRoleOverrideOut | None = None
    linked: list[LinkedEntitlement] = Field(default_factory=list)


class CatalogRoleListOut(BaseModel):
    """Paginated catalog role list."""

    items: list[CatalogRoleList]
    total: int


class CatalogVendorListOut(BaseModel):
    """Paginated vendor list."""

    items: list[CatalogVendorOut]
    total: int


class CatalogMetaOut(BaseModel):
    """Which catalog build is loaded."""

    version: str
    loaded_at: Any
    role_count: int


class CatalogSuggestion(BaseModel):
    """A ranked catalog-role candidate for one entitlement."""

    role_id: int
    vendor_code: str
    vendor: str | None
    product: str | None
    role_name: str
    confidence: float
    reason: str
    method: str
    privileged: bool


class CatalogLinkIn(BaseModel):
    """Manual link payload."""

    entitlement_id: int
    catalog_role_id: int


class CatalogOverrideIn(BaseModel):
    """Override payload: ``privileged: null`` clears the override."""

    privileged: bool | None = None
    notes: str | None = Field(default=None, max_length=2000)


class CatalogAutoLinkIn(BaseModel):
    """Auto-link preview or apply."""

    source_id: int
    dry_run: bool = True


class CatalogLinkSummary(BaseModel):
    """Catalog role attached to an entitlement, as rendered next to it (or ``null``)."""

    catalog_role_id: int
    role_name: str
    vendor_code: str
    vendor: str | None
    product: str | None
    privileged: bool
    privileged_basis: str | None
    link_method: str
    confidence: float
    description: str | None = None
    source_url: str | None = None


class CatalogSettingsIn(BaseModel):
    """Catalog settings payload."""

    auto_link_enabled: bool | None = None
    sync_privileged: bool | None = None
    naming_patterns: dict[str, list[str]] | None = None


class CatalogSettingsOut(BaseModel):
    """Catalog settings as stored."""

    auto_link_enabled: bool
    sync_privileged: bool
    naming_patterns: dict[str, Any]
    updated_at: Any = None


class CatalogReloadOut(BaseModel):
    """Diff summary returned by a reload."""

    loaded: bool
    version: str
    role_count: int
    created: int
    updated: int
    retired: int
    unchanged: int
    vendors: dict[str, int] = Field(default_factory=dict)


def effective_privileged(role: CatalogRole) -> bool:
    """Shipped flag, unless a tenant override says otherwise."""
    if role.override is not None and role.override.privileged is not None:
        return bool(role.override.privileged)
    return bool(role.privileged)


__all__ = [
    "CatalogAutoLinkIn",
    "CatalogCustomRoleIn",
    "CatalogLinkIn",
    "CatalogMetaOut",
    "CatalogOverrideIn",
    "CatalogReloadOut",
    "CatalogRoleData",
    "CatalogRoleDetail",
    "CatalogRoleList",
    "CatalogRoleListOut",
    "CatalogRoleOverrideOut",
    "CatalogSettingsIn",
    "CatalogSettingsOut",
    "CatalogSuggestion",
    "CatalogVendorData",
    "CatalogVendorOut",
    "CatalogVendorListOut",
    "CatalogVendorToggleIn",
    "CatalogVendorToggleOut",
    "LinkedEntitlement",
    "effective_privileged",
]
