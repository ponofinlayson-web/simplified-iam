"""The event catalog: domains and actions of the webhook event stream (Phase Q).

The stream rides the audit vocabulary: every ``append_audit`` action can become an event, and a
webhook subscribes to exact actions (``campaign.launched``), a whole namespace (``campaign.*``)
or ``*``. The catalog documents the domains shipped today plus their known actions — actions
added by later phases flow without a catalog change (they match by prefix); adding a whole new
*domain* is a one-row addition here (Phase R appends its NHI domains the same way).

Keep the catalog data-only: routers serve it verbatim and the UI renders it.
"""

from __future__ import annotations

from typing import Any

# (domain, description, known actions today). The action list is informational — subscriptions
# work on the pattern, not this list.
EVENT_CATALOG: list[dict[str, Any]] = [
    {
        "domain": "campaign",
        "description": "Certification campaigns: launch, decisions, stages, completion, evidence",
        "actions": [
            "campaign.launched",
            "campaign.stage_skipped",
            "campaign.signoff",
            "evidence.uploaded",
            "evidence.download",
            "evidence.deleted",
            "evidence.quota_exceeded",
            "role_certification.create",
            "role_certification.start",
            "role_certification.decide",
            "role_certification.complete",
            "role_certification.delete",
            "template.run",
        ],
    },
    {
        "domain": "identity",
        "description": "Identity and profile lifecycle",
        "actions": [
            "identity.create",
            "identity.update",
            "identity.delete",
            "identity.bulk_state",
            "identity.precedence_update",
            "identity_profile.create",
            "identity_profile.update",
            "lifecycle.events_derived",
        ],
    },
    {
        "domain": "access",
        "description": "Accounts, entitlements, access profiles, business roles, who-has",
        "actions": [
            "account.link",
            "account.unlink",
            "access_profile.assign",
            "access_profile.unassign",
            "access_profile.create",
            "access_profile.update",
            "access_profile.delete",
            "entitlement.update",
            "business_role.create",
            "business_role.update",
            "business_role.delete",
            "business_role.member_add",
            "business_role.member_remove",
            "who_has.viewed",
        ],
    },
    {
        "domain": "request",
        "description": "Access requests, approvals, birthright, overrides",
        "actions": [
            "request.auto_grant",
            "request.auto_revoke",
            "request.birthright_auto_approved",
            "request.birthright_routed",
            "request.bulk_cancel",
            "override.request",
            "override.decide",
            "review.reassign",
            "delegation.create",
            "delegation.cancel",
            "delegation.superseded",
        ],
    },
    {
        "domain": "remediation",
        "description": "Remediation tasks: opened, done, cancelled, sync-verified",
        "actions": [
            "remediation.open",
            "remediation.done",
            "remediation.cancel",
            "remediation.detected",
            "remediation.still_present",
            "remediation.reassign",
            "remediation.backfill",
        ],
    },
    {
        "domain": "source",
        "description": "Sources, uploads and sync runs",
        "actions": [
            "source.create",
            "source.update",
            "source.delete",
            "source.upload",
            "source.delta_reset",
            "sync.run",
        ],
    },
    {
        "domain": "governance",
        "description": "Policies, SOD violations, risk signals, automation rules",
        "actions": [
            "policy.create",
            "policy.update",
            "policy.delete",
            "policy.evaluate",
            "violation.acknowledge",
            "violation.reopen",
            "risk.evaluate",
            "automation.rule_create",
            "automation.rule_update",
            "automation.rule_delete",
            "automation.rule_clone",
            "automation.rule_fired",
            "automation.rule_failed",
        ],
    },
    {
        "domain": "notifications",
        "description": "Email/notification configuration and the outbox",
        "actions": [
            "email.settings_update",
            "email.settings_reset",
            "email.branding_update",
            "email.notification_settings",
            "email.test",
            "email.test_connection",
            "email.pump",
            "email.resend",
            "notification.policy_update",
            "notification.policy_reset",
            "notification.rule_create",
            "notification.rule_update",
            "notification.rule_delete",
            "notification.scan",
            "notification.template_reset",
            "notification.template_update",
        ],
    },
    {
        "domain": "catalog",
        "description": "SaaS role catalog administration",
        "actions": ["catalog.apply", "catalog.override", "catalog.reload", "catalog.settings"],
    },
    {
        "domain": "admin",
        "description": "Users, settings, auth, setup, secrets, saved views, UI settings",
        "actions": [
            "user.create",
            "user.update",
            "user.delete",
            "settings.update",
            "setup.admin_created",
            "auth.login",
            "auth.login_failed",
            "auth.logout",
            "auth.change_password",
            "auth.settings_update",
            "auth.test_connection",
            "secrets.rotate",
            "secrets.reencrypt",
            "saved_view.create",
            "saved_view.update",
            "saved_view.delete",
            "ui_settings.update",
        ],
    },
    {
        "domain": "integrations",
        "description": "Phase Q: webhooks, API keys, syslog, ITSM, ingestion, launch links",
        "actions": [
            "webhook.created",
            "webhook.updated",
            "webhook.deleted",
            "webhook.tested",
            "api_key.created",
            "api_key.revoked",
            "syslog.settings_updated",
            "syslog.tested",
            "itsm.config_updated",
            "itsm.tested",
            "remediation.external_synced",
            "ingestion.connector_created",
            "ingestion.connector_updated",
            "ingestion.connector_deleted",
            "ingestion.pulled",
            "config.exported",
            "config.imported",
            "launch_link.created",
            "launch_link.updated",
            "launch_link.deleted",
            "launch_link.launched",
        ],
    },
]

KNOWN_DOMAINS = tuple(entry["domain"] for entry in EVENT_CATALOG)


def event_matches(action: str, patterns: list[str]) -> bool:
    """True when ``action`` matches one subscription pattern.

    ``*`` matches everything, ``domain.*`` matches a namespace prefix, anything else is an exact
    action name. An empty pattern list matches nothing (a webhook subscribed to nothing must not
    receive the firehose).
    """
    for pattern in patterns or []:
        if pattern == "*":
            return True
        if pattern.endswith(".*") and action.startswith(pattern[:-1]):
            return True
        if pattern == action:
            return True
    return False


def catalog() -> list[dict[str, Any]]:
    """A copy of the catalog, safe to serialize."""
    return [dict(entry) for entry in EVENT_CATALOG]
