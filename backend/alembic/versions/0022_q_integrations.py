"""Phase Q: integrations — webhooks, API keys, syslog export, ITSM sync, ingestion, launch links.

Revision ID: 0021_q_integrations
Revises: 0020_p_stages_evidence
Create Date: 2027-01-02 05:00:00.000000

New tables:

- ``webhooks`` / ``webhook_events``   outbound webhook endpoints + the delivery outbox the
  emission hook in ``append_audit`` enqueues into (same transaction as the audit entry).
- ``api_keys``                        machine principals (sha-256 of the secret, role rides on
  the bound users row).
- ``syslog_settings`` / ``integration_state``  the RFC 5424 export target (singleton) and the
  key/value cursors (the syslog watermark lives here).
- ``itsm_configs`` / ``itsm_sync_queue``       ServiceNow / Jira connection + the outbound
  operation queue for remediation tasks.
- ``ingestion_connectors`` / ``ingested_events`` inbound audit-log connectors (Entra sign-ins,
  CloudTrail, Okta system log) and their normalized events.
- ``launch_links`` / ``launch_link_launches``  recorded deep links + one row per launch.

New columns (all nullable, additive):

- ``remediation_tasks.external_system / external_ref / external_status / external_url /
  external_synced_at``
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0022_q_integrations"
down_revision = "0021_export_schemas"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columns(table: str) -> set[str]:
    return {col["name"] for col in sa.inspect(op.get_bind()).get_columns(table)}


def _timestamp_columns() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    ]


def upgrade() -> None:
    tables = _tables()

    if "webhooks" not in tables:
        op.create_table(
            "webhooks",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("name", sa.String(length=120), nullable=False),
            sa.Column("url", sa.String(length=500), nullable=False),
            sa.Column("enabled", sa.Boolean(), nullable=False),
            sa.Column("events", sa.JSON(), nullable=False),
            sa.Column("secret", sa.Text(), nullable=True),
            sa.Column("created_by", sa.String(length=255), nullable=True),
            sa.Column("last_delivery_at", sa.DateTime(), nullable=True),
            sa.Column("last_error", sa.Text(), nullable=True),
            *_timestamp_columns(),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index(op.f("ix_webhooks_name"), "webhooks", ["name"], unique=False)

    if "webhook_events" not in tables:
        op.create_table(
            "webhook_events",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("webhook_id", sa.Integer(), nullable=False),
            sa.Column("audit_entry_id", sa.Integer(), nullable=True),
            sa.Column("event_type", sa.String(length=64), nullable=False),
            sa.Column("payload", sa.JSON(), nullable=False),
            sa.Column("status", sa.String(length=16), nullable=False),
            sa.Column("attempts", sa.Integer(), nullable=False),
            sa.Column("next_attempt_at", sa.DateTime(), nullable=False),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column("delivered_at", sa.DateTime(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.ForeignKeyConstraint(["webhook_id"], ["webhooks.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index(
            "ix_webhook_events_status_next",
            "webhook_events",
            ["webhook_id", "status", "next_attempt_at"],
            unique=False,
        )
        op.create_index(
            "ix_webhook_events_entry", "webhook_events", ["audit_entry_id"], unique=False
        )

    if "api_keys" not in tables:
        op.create_table(
            "api_keys",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("name", sa.String(length=120), nullable=False),
            sa.Column("key_hash", sa.String(length=64), nullable=False),
            sa.Column("prefix", sa.String(length=16), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=False),
            sa.Column("created_by", sa.String(length=255), nullable=True),
            sa.Column("expires_at", sa.DateTime(), nullable=True),
            sa.Column("revoked_at", sa.DateTime(), nullable=True),
            sa.Column("revoked_by", sa.String(length=255), nullable=True),
            sa.Column("last_used_at", sa.DateTime(), nullable=True),
            *_timestamp_columns(),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("key_hash", name="uq_api_keys_key_hash"),
        )
        op.create_index(op.f("ix_api_keys_user_id"), "api_keys", ["user_id"], unique=False)

    if "syslog_settings" not in tables:
        op.create_table(
            "syslog_settings",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("enabled", sa.Boolean(), nullable=False),
            sa.Column("host", sa.String(length=255), nullable=True),
            sa.Column("port", sa.Integer(), nullable=False),
            sa.Column("protocol", sa.String(length=8), nullable=False),
            sa.Column("facility", sa.Integer(), nullable=False),
            sa.Column("app_name", sa.String(length=48), nullable=False),
            sa.Column("max_batch", sa.Integer(), nullable=False),
            sa.Column("source", sa.String(length=8), nullable=False),
            sa.Column("updated_by", sa.String(length=255), nullable=True),
            *_timestamp_columns(),
            sa.PrimaryKeyConstraint("id"),
        )

    if "integration_state" not in tables:
        op.create_table(
            "integration_state",
            sa.Column("key", sa.String(length=64), nullable=False),
            sa.Column("value", sa.JSON(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.PrimaryKeyConstraint("key"),
        )

    if "itsm_configs" not in tables:
        op.create_table(
            "itsm_configs",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("name", sa.String(length=120), nullable=False),
            sa.Column("kind", sa.String(length=16), nullable=False),
            sa.Column("base_url", sa.String(length=500), nullable=False),
            sa.Column("username", sa.String(length=255), nullable=True),
            sa.Column("credential", sa.Text(), nullable=True),
            sa.Column("table", sa.String(length=64), nullable=False),
            sa.Column("project", sa.String(length=64), nullable=True),
            sa.Column("issue_type", sa.String(length=64), nullable=False),
            sa.Column("verify_tls", sa.Boolean(), nullable=False),
            sa.Column("enabled", sa.Boolean(), nullable=False),
            sa.Column("sync_on_create", sa.Boolean(), nullable=False),
            sa.Column("updated_by", sa.String(length=255), nullable=True),
            sa.Column("last_test_at", sa.DateTime(), nullable=True),
            sa.Column("last_test_ok", sa.Boolean(), nullable=True),
            *_timestamp_columns(),
            sa.PrimaryKeyConstraint("id"),
        )

    if "itsm_sync_queue" not in tables:
        op.create_table(
            "itsm_sync_queue",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("config_id", sa.Integer(), nullable=False),
            sa.Column("task_id", sa.Integer(), nullable=False),
            sa.Column("operation", sa.String(length=16), nullable=False),
            sa.Column("payload", sa.JSON(), nullable=False),
            sa.Column("status", sa.String(length=16), nullable=False),
            sa.Column("attempts", sa.Integer(), nullable=False),
            sa.Column("next_attempt_at", sa.DateTime(), nullable=False),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column("processed_at", sa.DateTime(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.ForeignKeyConstraint(["config_id"], ["itsm_configs.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index(
            "ix_itsm_sync_queue_status_next",
            "itsm_sync_queue",
            ["config_id", "status", "next_attempt_at"],
            unique=False,
        )
        op.create_index("ix_itsm_sync_queue_task", "itsm_sync_queue", ["task_id"], unique=False)

    if "ingestion_connectors" not in tables:
        op.create_table(
            "ingestion_connectors",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("name", sa.String(length=120), nullable=False),
            sa.Column("kind", sa.String(length=32), nullable=False),
            sa.Column("enabled", sa.Boolean(), nullable=False),
            sa.Column("config", sa.JSON(), nullable=False),
            sa.Column("credential", sa.Text(), nullable=True),
            sa.Column("interval_minutes", sa.Integer(), nullable=False),
            sa.Column("cursor", sa.JSON(), nullable=False),
            sa.Column("last_pulled_at", sa.DateTime(), nullable=True),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column("created_by", sa.String(length=255), nullable=True),
            *_timestamp_columns(),
            sa.PrimaryKeyConstraint("id"),
        )

    if "ingested_events" not in tables:
        op.create_table(
            "ingested_events",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("connector_id", sa.Integer(), nullable=False),
            sa.Column("occurred_at", sa.DateTime(), nullable=False),
            sa.Column("external_id", sa.String(length=255), nullable=False),
            sa.Column("actor", sa.String(length=255), nullable=True),
            sa.Column("actor_ip", sa.String(length=64), nullable=True),
            sa.Column("action", sa.String(length=64), nullable=False),
            sa.Column("target", sa.String(length=255), nullable=True),
            sa.Column("attributes", sa.JSON(), nullable=False),
            sa.Column("identity_id", sa.Integer(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.ForeignKeyConstraint(
                ["connector_id"], ["ingestion_connectors.id"], ondelete="CASCADE"
            ),
            sa.ForeignKeyConstraint(["identity_id"], ["identities.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("connector_id", "external_id", name="uq_ingested_external_id"),
        )
        op.create_index(
            "ix_ingested_events_connector_time",
            "ingested_events",
            ["connector_id", "occurred_at"],
            unique=False,
        )
        op.create_index("ix_ingested_events_actor", "ingested_events", ["actor"], unique=False)

    if "launch_links" not in tables:
        op.create_table(
            "launch_links",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("name", sa.String(length=120), nullable=False),
            sa.Column("url", sa.String(length=500), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("source_id", sa.Integer(), nullable=True),
            sa.Column("enabled", sa.Boolean(), nullable=False),
            sa.Column("created_by", sa.String(length=255), nullable=True),
            sa.Column("launch_count", sa.Integer(), nullable=False),
            sa.Column("last_launched_at", sa.DateTime(), nullable=True),
            *_timestamp_columns(),
            sa.ForeignKeyConstraint(["source_id"], ["data_sources.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
        )

    if "launch_link_launches" not in tables:
        op.create_table(
            "launch_link_launches",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("link_id", sa.Integer(), nullable=False),
            sa.Column("launched_by", sa.String(length=255), nullable=False),
            sa.Column("identity_id", sa.Integer(), nullable=True),
            sa.Column("ip_address", sa.String(length=64), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.ForeignKeyConstraint(["link_id"], ["launch_links.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["identity_id"], ["identities.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index(
            "ix_launch_link_launches_link_time",
            "launch_link_launches",
            ["link_id", "created_at"],
            unique=False,
        )

    task_columns = _columns("remediation_tasks") if "remediation_tasks" in tables else set()
    additions = [
        ("external_system", sa.String(length=16)),
        ("external_ref", sa.String(length=255)),
        ("external_status", sa.String(length=64)),
        ("external_url", sa.String(length=500)),
        ("external_synced_at", sa.DateTime()),
    ]
    for name, col_type in additions:
        if name not in task_columns:
            op.add_column("remediation_tasks", sa.Column(name, col_type, nullable=True))
    if "remediation_tasks" in tables:
        existing = {
            ix["name"] for ix in sa.inspect(op.get_bind()).get_indexes("remediation_tasks")
        }
        if "ix_remediation_tasks_external_ref" not in existing:
            op.create_index(
                "ix_remediation_tasks_external_ref", "remediation_tasks", ["external_ref"]
            )


def downgrade() -> None:
    tables = _tables()
    if "remediation_tasks" in _tables():
        indexes = {
            ix["name"] for ix in sa.inspect(op.get_bind()).get_indexes("remediation_tasks")
        }
        if "ix_remediation_tasks_external_ref" in indexes:
            op.drop_index("ix_remediation_tasks_external_ref", table_name="remediation_tasks")
    task_columns = _columns("remediation_tasks") if "remediation_tasks" in tables else set()
    for name in (
        "external_ref",
        "external_synced_at",
        "external_url",
        "external_status",
        "external_system",
    ):
        if name in task_columns:
            op.drop_column("remediation_tasks", name)
    for table in (
        "launch_link_launches",
        "launch_links",
        "ingested_events",
        "ingestion_connectors",
        "itsm_sync_queue",
        "itsm_configs",
        "integration_state",
        "syslog_settings",
        "api_keys",
        "webhook_events",
        "webhooks",
    ):
        if table in tables:
            op.drop_table(table)
