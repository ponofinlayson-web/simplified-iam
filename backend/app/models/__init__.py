"""SQLAlchemy models (one aggregate per module)."""

from app.models.access_profile import AccessProfile
from app.models.account import Account, AccountEntitlement
from app.models.audit import AuditChainHead, AuditEntry
from app.models.campaign import Campaign, CampaignItem
from app.models.catalog import (
    CatalogMeta,
    CatalogRole,
    CatalogRoleOverride,
    CatalogSettings,
    CatalogVendor,
    EntitlementCatalogLink,
)
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.models.identity_profile import IdentityProfile
from app.models.source import DataSource, SourceFile
from app.models.sync import SyncRun
from app.models.user import User

__all__ = [
    "AccessProfile",
    "Account",
    "AccountEntitlement",
    "AuditChainHead",
    "AuditEntry",
    "Campaign",
    "CampaignItem",
    "CatalogMeta",
    "CatalogRole",
    "CatalogRoleOverride",
    "CatalogSettings",
    "CatalogVendor",
    "DataSource",
    "Entitlement",
    "EntitlementCatalogLink",
    "Identity",
    "IdentityProfile",
    "SourceFile",
    "SyncRun",
    "User",
]
