"""Email: settings singleton, notification preferences and the durable outbox

Revision ID: 0007_email_outbox
Revises: 0006_role_catalog
Create Date: 2026-12-25 01:55:00.000000

``email_settings`` and ``notification_settings`` are singletons (``id = 1``): one row per
instance, created on first save and read back by the scheduler and the sender. ``email_messages``
is the outbox the scheduler pumps. The index on (status, next_attempt_at) is the pump's only
access path, so a large log never turns a tick into a scan.

Every step is guarded so a replayed migration (a database that already carries the tables, as
after ``Base.metadata.create_all``) is a no-op instead of a "table already exists" error.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0007_email_outbox"
down_revision = "0006_role_catalog"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    existing = _tables()
    if "email_settings" not in existing:
        op.create_table(
            "email_settings",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("enabled", sa.Boolean(), nullable=False),
            sa.Column("preset", sa.String(length=64), nullable=False),
            sa.Column("host", sa.String(length=255), nullable=True),
            sa.Column("port", sa.Integer(), nullable=True),
            sa.Column("security", sa.String(length=16), nullable=False),
            sa.Column("auth", sa.String(length=24), nullable=False),
            sa.Column("username", sa.String(length=255), nullable=True),
            sa.Column("secret", sa.Text(), nullable=True),
            sa.Column("oauth2_tenant", sa.String(length=255), nullable=True),
            sa.Column("oauth2_client_id", sa.String(length=255), nullable=True),
            sa.Column("oauth2_client_secret", sa.Text(), nullable=True),
            sa.Column("oauth2_scope", sa.String(length=500), nullable=True),
            sa.Column("oauth2_token_url", sa.String(length=500), nullable=True),
            sa.Column("from_email", sa.String(length=255), nullable=True),
            sa.Column("from_name", sa.String(length=120), nullable=True),
            sa.Column("reply_to", sa.String(length=255), nullable=True),
            sa.Column("envelope_from", sa.String(length=255), nullable=True),
            sa.Column("helo_hostname", sa.String(length=255), nullable=True),
            sa.Column("timeout_seconds", sa.Integer(), nullable=False),
            sa.Column("verify_tls", sa.Boolean(), nullable=False),
            sa.Column("tls_ca_pem", sa.Text(), nullable=True),
            sa.Column("headers", sa.JSON(), nullable=False),
            sa.Column("dev_sink", sa.String(length=16), nullable=False),
            sa.Column("source", sa.String(length=8), nullable=False),
            sa.Column("verified_at", sa.DateTime(), nullable=True),
            sa.Column("updated_by", sa.String(length=255), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )

    if "notification_settings" not in existing:
        op.create_table(
            "notification_settings",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("campaign_launched", sa.Boolean(), nullable=False),
            sa.Column("campaign_reminder", sa.Boolean(), nullable=False),
            sa.Column("campaign_overdue", sa.Boolean(), nullable=False),
            sa.Column("campaign_completed", sa.Boolean(), nullable=False),
            sa.Column("campaign_cancelled", sa.Boolean(), nullable=False),
            sa.Column("sync_failed_alert", sa.Boolean(), nullable=False),
            sa.Column("reminder_days_before", sa.JSON(), nullable=False),
            sa.Column("overdue_escalate_to_admins", sa.Boolean(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )

    if "email_messages" not in existing:
        op.create_table(
            "email_messages",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("dedupe_key", sa.String(length=255), nullable=True),
            sa.Column("to", sa.JSON(), nullable=False),
            sa.Column("cc", sa.JSON(), nullable=False),
            sa.Column("subject", sa.String(length=500), nullable=False),
            sa.Column("body_text", sa.Text(), nullable=False),
            sa.Column("body_html", sa.Text(), nullable=True),
            sa.Column("template_key", sa.String(length=64), nullable=True),
            sa.Column("context", sa.JSON(), nullable=False),
            sa.Column("reference_type", sa.String(length=64), nullable=True),
            sa.Column("reference_id", sa.String(length=64), nullable=True),
            sa.Column("status", sa.String(length=16), nullable=False),
            sa.Column("skip_reason", sa.String(length=64), nullable=True),
            sa.Column("attempts", sa.Integer(), nullable=False),
            sa.Column("next_attempt_at", sa.DateTime(), nullable=False),
            sa.Column("last_error_code", sa.String(length=32), nullable=True),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column("sent_at", sa.DateTime(), nullable=True),
            sa.Column("message_id", sa.String(length=255), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("last_attempt_at", sa.DateTime(), nullable=True),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("dedupe_key", name="uq_email_message_dedupe"),
        )
        op.create_index(
            "ix_email_messages_status_next", "email_messages", ["status", "next_attempt_at"]
        )
        op.create_index(
            "ix_email_messages_reference",
            "email_messages",
            ["reference_type", "reference_id"],
        )
        op.create_index(
            "ix_email_messages_template_key", "email_messages", ["template_key"]
        )


def downgrade() -> None:
    existing = _tables()
    if "email_messages" in existing:
        op.drop_table("email_messages")
    if "notification_settings" in existing:
        op.drop_table("notification_settings")
    if "email_settings" in existing:
        op.drop_table("email_settings")
