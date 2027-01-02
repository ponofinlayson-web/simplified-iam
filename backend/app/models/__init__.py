"""SQLAlchemy models (one aggregate per module)."""

from app.models.access_profile import AccessProfile
from app.models.account import Account, AccountEntitlement
from app.models.audit import AuditChainHead, AuditEntry
from app.models.auth_settings import AuthSettings
from app.models.automation import AutomationRule, AutomationRun
from app.models.business_role import BusinessRole
from app.models.campaign import Campaign, CampaignItem
from app.models.campaign_stages import (
    CampaignItemDecision,
    CampaignSignoff,
    CampaignStage,
    EvidenceItem,
)
from app.models.campaign_template import CampaignTemplate, CampaignTemplateRun
from app.models.catalog import (
    CatalogMeta,
    CatalogRole,
    CatalogRoleOverride,
    CatalogSettings,
    CatalogVendor,
    EntitlementCatalogLink,
)
from app.models.delegation import ApprovalDelegation
from app.models.email import EmailBranding, EmailMessage, EmailSettings, NotificationSettings
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.models.identity_profile import IdentityProfile
from app.models.identity_settings import IdentitySettings
from app.models.integrations import (
    ApiKey,
    IngestedEvent,
    IngestionConnector,
    IntegrationState,
    ItsmConfig,
    ItsmSyncQueue,
    LaunchLink,
    LaunchLinkLaunch,
    SyslogSettings,
    Webhook,
    WebhookEvent,
)
from app.models.lifecycle import LifecycleEvent
from app.models.notifications import (
    Notification,
    NotificationPolicy,
    NotificationRule,
    NotificationTemplate,
    ReminderState,
)
from app.models.remediation import RemediationTask
from app.models.report import ReportRun, ScheduledReport
from app.models.requests import AccessRequest, AccessRequestApproval, AccessRequestComment
from app.models.risk import RiskSettings, RiskSignal
from app.models.role_certification import RoleCertification, RoleCertificationItem
from app.models.routing import RoutingSettings, SelfApprovalOverride
from app.models.saved_view import SavedView
from app.models.scheduler import SchedulerLease
from app.models.sod import PolicyViolation, SodPolicy
from app.models.source import DataSource, SourceFile
from app.models.source_delta import SourceDeltaState
from app.models.source_export_schema import SourceExportSchema
from app.models.sync import SyncRun
from app.models.ui_settings import UiSettings
from app.models.user import User

__all__ = [
    "AccessProfile",
    "AccessRequest",
    "AccessRequestApproval",
    "AccessRequestComment",
    "Account",
    "AccountEntitlement",
    "ApiKey",
    "ApprovalDelegation",
    "AuditChainHead",
    "AuditEntry",
    "AuthSettings",
    "AutomationRule",
    "AutomationRun",
    "BusinessRole",
    "Campaign",
    "CampaignItem",
    "CampaignItemDecision",
    "CampaignSignoff",
    "CampaignStage",
    "CampaignTemplate",
    "CampaignTemplateRun",
    "CatalogMeta",
    "CatalogRole",
    "CatalogRoleOverride",
    "CatalogSettings",
    "CatalogVendor",
    "DataSource",
    "EmailBranding",
    "EmailMessage",
    "EmailSettings",
    "Entitlement",
    "EntitlementCatalogLink",
    "EvidenceItem",
    "Identity",
    "IdentityProfile",
    "IdentitySettings",
    "IngestedEvent",
    "IngestionConnector",
    "IntegrationState",
    "ItsmConfig",
    "ItsmSyncQueue",
    "LaunchLink",
    "LaunchLinkLaunch",
    "LifecycleEvent",
    "Notification",
    "NotificationPolicy",
    "NotificationRule",
    "NotificationSettings",
    "NotificationTemplate",
    "ReminderState",
    "RemediationTask",
    "ReportRun",
    "ScheduledReport",
    "RiskSettings",
    "RiskSignal",
    "RoleCertification",
    "RoleCertificationItem",
    "RoutingSettings",
    "SavedView",
    "SchedulerLease",
    "SelfApprovalOverride",
    "SodPolicy",
    "PolicyViolation",
    "SourceDeltaState",
    "SourceExportSchema",
    "SourceFile",
    "SyslogSettings",
    "SyncRun",
    "UiSettings",
    "User",
    "Webhook",
    "WebhookEvent",
]
