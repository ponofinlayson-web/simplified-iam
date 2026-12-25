"""Role catalog models: shipped vendors/roles, tenant overrides, entitlement links."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.models.mixins import utcnow


class CatalogVendor(Base):
    """A vendor whose built-in roles ship with the app."""

    __tablename__ = "catalog_vendors"

    code: Mapped[str] = mapped_column(String(64), primary_key=True)
    vendor: Mapped[str] = mapped_column(String(120), nullable=False)
    product: Mapped[str] = mapped_column(String(120), nullable=False)
    docs_url: Mapped[str] = mapped_column(String(1024), nullable=False)
    description_license: Mapped[str] = mapped_column(String(32), nullable=False)
    license_note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    reviewed_at: Mapped[str] = mapped_column(String(10), nullable=False)
    role_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    privileged_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # ``None`` only until the loader's first seed, which applies the file's enabled_by_default.
    enabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True, index=True)

    roles: Mapped[list[CatalogRole]] = relationship(  # noqa: RUF012
        "CatalogRole", back_populates="vendor_ref", cascade="all, delete-orphan"
    )


class CatalogRole(Base):
    """One built-in role of a vendor, with its explainable privileged flag.

    ``origin`` is ``native`` for shipped roles and ``custom`` for roles a tenant created inside
    a vendor. Only native roles are touched by the loader; custom roles behave like native ones
    everywhere else (links, overrides, classification, reviews).
    """

    __tablename__ = "catalog_roles"
    __table_args__ = (
        UniqueConstraint("vendor_code", "key", name="uq_catalog_role_vendor_key"),
        Index("ix_catalog_roles_vendor", "vendor_code"),
        Index("ix_catalog_roles_privileged", "privileged"),
        Index("ix_catalog_roles_origin", "origin"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    vendor_code: Mapped[str] = mapped_column(
        ForeignKey("catalog_vendors.code", ondelete="CASCADE"), nullable=False
    )
    key: Mapped[str] = mapped_column(String(128), nullable=False)
    origin: Mapped[str] = mapped_column(String(16), nullable=False, default="native")
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    category: Mapped[str] = mapped_column(String(64), nullable=False, default="Other")
    tier: Mapped[str] = mapped_column(String(16), nullable=False, default="other")
    privileged: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    privileged_basis: Mapped[str | None] = mapped_column(String(32), nullable=True)
    privileged_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    source_url: Mapped[str] = mapped_column(String(1024), nullable=False, default="")
    attributes: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    actions: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    retired_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    vendor_ref: Mapped[CatalogVendor] = relationship("CatalogVendor", back_populates="roles")
    override: Mapped[CatalogRoleOverride | None] = relationship(
        "CatalogRoleOverride",
        back_populates="role",
        cascade="all, delete-orphan",
        uselist=False,
        lazy="selectin",
    )
    links: Mapped[list[EntitlementCatalogLink]] = relationship(  # noqa: RUF012
        "EntitlementCatalogLink", back_populates="role", cascade="all, delete-orphan"
    )


class CatalogRoleOverride(Base):
    """Tenant-level privileged override; shipped data is never edited."""

    __tablename__ = "catalog_role_overrides"

    catalog_role_id: Mapped[int] = mapped_column(
        ForeignKey("catalog_roles.id", ondelete="CASCADE"), primary_key=True
    )
    privileged: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    role: Mapped[CatalogRole] = relationship("CatalogRole", back_populates="override")


class EntitlementCatalogLink(Base):
    """At most one catalog role per entitlement."""

    __tablename__ = "entitlement_catalog_links"
    __table_args__ = (Index("ix_entcl_role", "catalog_role_id"),)

    entitlement_id: Mapped[int] = mapped_column(
        ForeignKey("entitlements.id", ondelete="CASCADE"), primary_key=True
    )
    catalog_role_id: Mapped[int] = mapped_column(
        ForeignKey("catalog_roles.id", ondelete="CASCADE"), nullable=False
    )
    link_method: Mapped[str] = mapped_column(String(16), nullable=False, default="auto")
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    created_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    dismissed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    role: Mapped[CatalogRole] = relationship("CatalogRole", back_populates="links")
    entitlement: Mapped[Any] = relationship("Entitlement")


class CatalogSettings(Base):
    """Singleton tenant settings for the catalog."""

    __tablename__ = "catalog_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    auto_link_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    sync_privileged: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    naming_patterns: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )


class CatalogMeta(Base):
    """Single row: which catalog build is loaded."""

    __tablename__ = "catalog_meta"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    version: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    loaded_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    role_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
