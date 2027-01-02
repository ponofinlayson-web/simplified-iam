"""Effective email configuration: the DB singleton, or the environment when no row exists.

Two sources, one rule: **the database row wins when it exists**. An operator who never opens
the UI sets ``SIA_SMTP_HOST`` and friends and gets a working configuration; the modal then shows
it read-only ("configured by the environment; change the deployment to edit") and still allows
**Test connection** / **Send test email**, because those do not change the configuration.
Saving in the UI creates the DB row, which from then on takes precedence.
"""

from __future__ import annotations

import secrets as secrets_module
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.settings import get_settings
from app.models.email import EmailSettings, NotificationSettings
from app.schemas.email import (
    EmailSettingsIn,
    EmailSettingsOut,
    NotificationSettingsIn,
    NotificationSettingsOut,
)

DEFAULT_OAUTH2_SCOPE = "https://outlook.office365.com/.default"
DEFAULT_OAUTH2_TOKEN_URL = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"

# Status pill shown on the Settings page. ``not_configured`` means neither the DB nor the
# environment carries a usable configuration.
STATUS_NOT_CONFIGURED = "not_configured"
STATUS_DISABLED = "disabled"
STATUS_UNVERIFIED = "unverified"
STATUS_VERIFIED = "verified"
STATUS_ENV = "env"


@dataclass(frozen=True)
class ResolvedEmailConfig:
    """Everything the sender needs, resolved from either source.

    ``secret`` and ``oauth2_client_secret`` are the only place the values ever appear; they are
    never serialised into an API payload, an audit entry, a log line or the outbox.
    """

    enabled: bool
    preset: str
    host: str | None
    port: int | None
    security: str
    auth: str
    username: str | None
    secret: str | None
    oauth2_tenant: str | None
    oauth2_client_id: str | None
    oauth2_client_secret: str | None
    oauth2_scope: str | None
    oauth2_token_url: str | None
    from_email: str | None
    from_name: str | None
    reply_to: str | None
    envelope_from: str | None
    helo_hostname: str | None
    timeout_seconds: int
    verify_tls: bool
    tls_ca_pem: str | None
    headers: dict[str, Any]
    dev_sink: str
    source: str
    verified_at: datetime | None
    updated_by: str | None
    updated_at: datetime | None

    @property
    def configured(self) -> bool:
        return bool(self.host and self.from_email)

    def token_url(self) -> str:
        """OAuth2 token endpoint: explicit, or the Microsoft template with the tenant."""
        if self.oauth2_token_url:
            return self.oauth2_token_url
        return DEFAULT_OAUTH2_TOKEN_URL.replace("{tenant}", self.oauth2_tenant or "")

    def scope(self) -> str:
        return self.oauth2_scope or DEFAULT_OAUTH2_SCOPE

    def transport_auth(self) -> str:
        """Authentication the transport should attempt (``none`` | ``password`` | ``oauth2``)."""
        if self.auth == "password":
            return "password" if self.secret else "none"
        if self.auth == "oauth2_client":
            if self.oauth2_client_id and self.oauth2_client_secret:
                return "oauth2"
            return "none"
        return "none"


def _env_settings() -> EmailSettings:
    """Build a transient settings object from ``SIA_SMTP_*`` (never persisted)."""
    env = get_settings()
    return EmailSettings(
        id=1,
        enabled=bool(env.smtp_enabled),
        preset="custom",
        host=env.smtp_host,
        port=env.smtp_port,
        security=env.smtp_security,
        auth=env.smtp_auth,
        username=env.smtp_username,
        secret=env.smtp_password,
        from_email=env.smtp_from_email,
        from_name=env.smtp_from_name,
        verify_tls=env.smtp_verify_tls,
        tls_ca_pem=env.smtp_ca_pem,
        timeout_seconds=15,
        headers={},
        dev_sink="none",
        source="env",
    )


def env_configured() -> bool:
    """True when the environment carries an SMTP host (and no DB row has been saved)."""
    env = get_settings()
    return bool(env.smtp_host)


async def db_settings(db: AsyncSession) -> EmailSettings | None:
    """Return the persisted singleton, or None when nothing has been saved yet."""
    return await db.scalar(select(EmailSettings).where(EmailSettings.id == 1))


async def notification_settings(db: AsyncSession) -> NotificationSettings:
    """Return the notification singleton, creating the default row when absent."""
    row = await db.scalar(select(NotificationSettings).where(NotificationSettings.id == 1))
    if row is None:
        row = NotificationSettings(id=1)
        db.add(row)
        await db.flush()
    return row


async def resolve_config(db: AsyncSession) -> ResolvedEmailConfig:
    """Resolve the effective configuration: DB row first, then the environment."""
    row = await db_settings(db)
    if row is not None:
        return ResolvedEmailConfig(
            enabled=row.enabled,
            preset=row.preset,
            host=row.host,
            port=row.port,
            security=row.security,
            auth=row.auth,
            username=row.username,
            secret=row.secret,
            oauth2_tenant=row.oauth2_tenant,
            oauth2_client_id=row.oauth2_client_id,
            oauth2_client_secret=row.oauth2_client_secret,
            oauth2_scope=row.oauth2_scope,
            oauth2_token_url=row.oauth2_token_url,
            from_email=row.from_email,
            from_name=row.from_name,
            reply_to=row.reply_to,
            envelope_from=row.envelope_from,
            helo_hostname=row.helo_hostname,
            timeout_seconds=row.timeout_seconds,
            verify_tls=row.verify_tls,
            tls_ca_pem=row.tls_ca_pem,
            headers=dict(row.headers or {}),
            dev_sink=row.dev_sink,
            source=row.source,
            verified_at=row.verified_at,
            updated_by=row.updated_by,
            updated_at=row.updated_at,
        )
    if env_configured():
        env_row = _env_settings()
        return ResolvedEmailConfig(
            enabled=env_row.enabled,
            preset=env_row.preset,
            host=env_row.host,
            port=env_row.port,
            security=env_row.security,
            auth=env_row.auth,
            username=env_row.username,
            secret=env_row.secret,
            oauth2_tenant=None,
            oauth2_client_id=None,
            oauth2_client_secret=None,
            oauth2_scope=None,
            oauth2_token_url=None,
            from_email=env_row.from_email,
            from_name=env_row.from_name,
            reply_to=None,
            envelope_from=None,
            helo_hostname=None,
            timeout_seconds=env_row.timeout_seconds,
            verify_tls=env_row.verify_tls,
            tls_ca_pem=env_row.tls_ca_pem,
            headers={},
            dev_sink="none",
            source="env",
            verified_at=None,
            updated_by=None,
            updated_at=None,
        )
    return ResolvedEmailConfig(
        enabled=False,
        preset="custom",
        host=None,
        port=None,
        security="none",
        auth="none",
        username=None,
        secret=None,
        oauth2_tenant=None,
        oauth2_client_id=None,
        oauth2_client_secret=None,
        oauth2_scope=None,
        oauth2_token_url=None,
        from_email=None,
        from_name=None,
        reply_to=None,
        envelope_from=None,
        helo_hostname=None,
        timeout_seconds=15,
        verify_tls=True,
        tls_ca_pem=None,
        headers={},
        dev_sink="none",
        source="db",
        verified_at=None,
        updated_by=None,
        updated_at=None,
    )


def config_status(config: ResolvedEmailConfig) -> str:
    """The status pill for the Email card."""
    if config.source == "env":
        return STATUS_ENV
    if not config.configured:
        return STATUS_NOT_CONFIGURED
    if not config.enabled:
        return STATUS_DISABLED
    if config.verified_at is not None:
        return STATUS_VERIFIED
    return STATUS_UNVERIFIED


def settings_out(config: ResolvedEmailConfig) -> EmailSettingsOut:
    """Serialise a configuration without ever including a secret value."""
    return EmailSettingsOut(
        enabled=config.enabled,
        preset=config.preset,
        host=config.host,
        port=config.port,
        security=config.security,
        auth=config.auth,
        username=config.username,
        has_secret=bool(config.secret),
        oauth2_tenant=config.oauth2_tenant,
        oauth2_client_id=config.oauth2_client_id,
        has_oauth2_client_secret=bool(config.oauth2_client_secret),
        oauth2_scope=config.oauth2_scope,
        oauth2_token_url=config.oauth2_token_url,
        from_email=config.from_email,
        from_name=config.from_name,
        reply_to=config.reply_to,
        envelope_from=config.envelope_from,
        helo_hostname=config.helo_hostname,
        timeout_seconds=config.timeout_seconds,
        verify_tls=config.verify_tls,
        has_tls_ca=bool(config.tls_ca_pem),
        headers=dict(config.headers),
        dev_sink=config.dev_sink,
        source=config.source,
        verified_at=config.verified_at,
        updated_by=config.updated_by,
        updated_at=config.updated_at,
        status=config_status(config),
        can_edit=config.source != "env",
    )


async def reset_settings(db: AsyncSession) -> bool:
    """Delete the DB singleton so the effective config falls back to the environment.

    Returns True when a row was removed. An operator uses this to hand control back to the
    deployment (``SIA_SMTP_*``) after configuring SMTP in the UI.
    """
    row = await db_settings(db)
    if row is None:
        return False
    await db.delete(row)
    return True


async def apply_settings(
    db: AsyncSession,
    payload: EmailSettingsIn,
    *,
    actor: str,
    existing: EmailSettings | None = None,
) -> tuple[EmailSettings, dict[str, Any]]:
    """Create or update the singleton and return it with a change summary.

    Secrets are write-only: a payload without a secret keeps the stored one, and the change
    summary records only that it changed (``"***"``), never the value.
    """
    row = existing if existing is not None else await db_settings(db)
    if row is None:
        row = EmailSettings(id=1)
        db.add(row)
    before = {
        "enabled": bool(row.enabled),
        "preset": row.preset,
        "host": row.host,
        "port": row.port,
        "security": row.security,
        "auth": row.auth,
        "username": row.username,
        "oauth2_tenant": row.oauth2_tenant,
        "oauth2_client_id": row.oauth2_client_id,
        "oauth2_scope": row.oauth2_scope,
        "oauth2_token_url": row.oauth2_token_url,
        "from_email": row.from_email,
        "from_name": row.from_name,
        "reply_to": row.reply_to,
        "envelope_from": row.envelope_from,
        "helo_hostname": row.helo_hostname,
        "timeout_seconds": row.timeout_seconds,
        "verify_tls": bool(row.verify_tls),
        "tls_ca_pem": bool(row.tls_ca_pem),
        "headers": dict(row.headers or {}),
        "dev_sink": row.dev_sink,
    }
    row.enabled = payload.enabled
    row.preset = payload.preset
    row.host = payload.host
    row.port = payload.port
    row.security = payload.security
    row.auth = payload.auth
    row.username = payload.username
    row.oauth2_tenant = payload.oauth2_tenant
    row.oauth2_client_id = payload.oauth2_client_id
    row.oauth2_scope = payload.oauth2_scope
    row.oauth2_token_url = payload.oauth2_token_url
    row.from_email = payload.from_email
    row.from_name = payload.from_name
    row.reply_to = payload.reply_to
    row.envelope_from = payload.envelope_from
    row.helo_hostname = payload.helo_hostname
    row.timeout_seconds = payload.timeout_seconds
    row.verify_tls = payload.verify_tls
    row.tls_ca_pem = payload.tls_ca_pem or None
    row.headers = dict(payload.headers)
    row.dev_sink = payload.dev_sink
    row.source = "db"
    row.updated_by = actor
    if payload.secret:
        row.secret = payload.secret
    if payload.oauth2_client_secret:
        row.oauth2_client_secret = payload.oauth2_client_secret
    changes: dict[str, Any] = {}
    if before["enabled"] != bool(row.enabled):
        changes["enabled"] = {"before": before["enabled"], "after": bool(row.enabled)}
    if before["preset"] != row.preset:
        changes["preset"] = {"before": before["preset"], "after": row.preset}
    if before["host"] != row.host:
        changes["host"] = {"before": before["host"], "after": row.host}
    if before["port"] != row.port:
        changes["port"] = {"before": before["port"], "after": row.port}
    if before["security"] != row.security:
        changes["security"] = {"before": before["security"], "after": row.security}
    if before["auth"] != row.auth:
        changes["auth"] = {"before": before["auth"], "after": row.auth}
    if before["username"] != row.username:
        changes["username"] = {"before": before["username"], "after": row.username}
    if payload.secret:
        changes["secret"] = "***"
    # ``or None`` on BOTH sides: the UI stores empty OAuth2 fields as "" and the
    # stored row keeps them, so a one-sided normalization flagged every save as a
    # change and wiped the verification (audit showed before:"" / after:"").
    if (before["oauth2_tenant"] or None) != (row.oauth2_tenant or None):
        changes["oauth2_tenant"] = {"before": before["oauth2_tenant"], "after": row.oauth2_tenant}
    if (before["oauth2_client_id"] or None) != (row.oauth2_client_id or None):
        changes["oauth2_client_id"] = {
            "before": before["oauth2_client_id"],
            "after": row.oauth2_client_id,
        }
    if payload.oauth2_client_secret:
        changes["oauth2_client_secret"] = "***"
    if before["from_email"] != row.from_email:
        changes["from_email"] = {"before": before["from_email"], "after": row.from_email}
    if before["from_name"] != row.from_name:
        changes["from_name"] = {"before": before["from_name"], "after": row.from_name}
    if before["reply_to"] != row.reply_to:
        changes["reply_to"] = {"before": before["reply_to"], "after": row.reply_to}
    if before["envelope_from"] != row.envelope_from:
        changes["envelope_from"] = {
            "before": before["envelope_from"],
            "after": row.envelope_from,
        }
    if before["helo_hostname"] != row.helo_hostname:
        changes["helo_hostname"] = {"before": before["helo_hostname"], "after": row.helo_hostname}
    if before["timeout_seconds"] != row.timeout_seconds:
        changes["timeout_seconds"] = {
            "before": before["timeout_seconds"],
            "after": row.timeout_seconds,
        }
    if before["verify_tls"] != bool(row.verify_tls):
        changes["verify_tls"] = {"before": before["verify_tls"], "after": bool(row.verify_tls)}
    if before["tls_ca_pem"] != bool(row.tls_ca_pem):
        changes["tls_ca_pem"] = "***" if row.tls_ca_pem else {"before": True, "after": False}
    if before["headers"] != dict(row.headers):
        changes["headers"] = {"before": before["headers"], "after": dict(row.headers)}
    if before["dev_sink"] != row.dev_sink:
        changes["dev_sink"] = {"before": before["dev_sink"], "after": row.dev_sink}
    # A real configuration change invalidates a previous verification; an identical
    # save (nothing changed — the audit entry shows ``changes: {}``) keeps the
    # recorded one. Re-entering a credential counts as a change (``***`` above).
    if changes:
        row.verified_at = None
    await db.flush()
    return row, changes


def notification_settings_out(row: NotificationSettings) -> NotificationSettingsOut:
    """Serialise the notification preferences."""
    return NotificationSettingsOut(
        campaign_launched=row.campaign_launched,
        campaign_reminder=row.campaign_reminder,
        campaign_overdue=row.campaign_overdue,
        campaign_completed=row.campaign_completed,
        campaign_cancelled=row.campaign_cancelled,
        sync_failed_alert=row.sync_failed_alert,
        reminder_days_before=[int(day) for day in (row.reminder_days_before or [])],
        overdue_escalate_to_admins=row.overdue_escalate_to_admins,
    )


async def apply_notification_settings(
    db: AsyncSession, payload: NotificationSettingsIn
) -> NotificationSettings:
    """Update the notification singleton (defaults are the model's)."""
    row = await notification_settings(db)
    row.campaign_launched = payload.campaign_launched
    row.campaign_reminder = payload.campaign_reminder
    row.campaign_overdue = payload.campaign_overdue
    row.campaign_completed = payload.campaign_completed
    row.campaign_cancelled = payload.campaign_cancelled
    row.sync_failed_alert = payload.sync_failed_alert
    row.reminder_days_before = list(payload.reminder_days_before)
    row.overdue_escalate_to_admins = payload.overdue_escalate_to_admins
    await db.flush()
    return row


def apply_to_config(config: ResolvedEmailConfig, payload: EmailSettingsIn) -> ResolvedEmailConfig:
    """Overlay an unsaved payload onto the effective config (test connection / test message).

    The modal tests *what the operator typed*, not what is persisted, so a wrong password is
    caught before saving. A payload without a secret keeps the stored one.
    """
    return replace(
        config,
        enabled=payload.enabled,
        preset=payload.preset,
        host=payload.host or config.host,
        port=payload.port or config.port,
        security=payload.security,
        auth=payload.auth,
        username=payload.username if payload.username is not None else config.username,
        secret=payload.secret or config.secret,
        oauth2_tenant=payload.oauth2_tenant or config.oauth2_tenant,
        oauth2_client_id=payload.oauth2_client_id or config.oauth2_client_id,
        oauth2_client_secret=payload.oauth2_client_secret or config.oauth2_client_secret,
        oauth2_scope=payload.oauth2_scope or config.oauth2_scope,
        oauth2_token_url=payload.oauth2_token_url or config.oauth2_token_url,
        from_email=payload.from_email or config.from_email,
        from_name=payload.from_name or config.from_name,
        reply_to=payload.reply_to or config.reply_to,
        envelope_from=payload.envelope_from or config.envelope_from,
        helo_hostname=payload.helo_hostname or config.helo_hostname,
        timeout_seconds=payload.timeout_seconds or config.timeout_seconds,
        verify_tls=payload.verify_tls,
        tls_ca_pem=payload.tls_ca_pem or config.tls_ca_pem,
        headers=payload.headers or config.headers,
        dev_sink=payload.dev_sink,
    )


def redact_context(context: dict[str, Any] | None) -> dict[str, Any]:
    """Strip secret-shaped keys from a template context before it is stored in the outbox."""
    out: dict[str, Any] = {}
    for key, value in (context or {}).items():
        if any(marker in key.lower() for marker in ("secret", "password", "token", "api_key")):
            out[key] = "***"
        elif isinstance(value, dict):
            out[key] = redact_context(value)
        else:
            out[key] = value
    return out


def new_message_id(from_email: str | None = None) -> str:
    """Generate the Message-ID used for an outgoing message.

    The domain comes from the From address when there is one: a resolvable,
    From-aligned Message-ID domain is a deliverability signal. ``localhost`` is
    only the fallback for a not-yet-configured sender.
    """
    domain = from_email.rsplit("@", 1)[-1] if from_email and "@" in from_email else "localhost"
    return f"<{secrets_module.token_hex(16)}@{domain}>"
