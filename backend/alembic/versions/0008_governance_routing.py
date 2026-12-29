"""Phase H: authoritative precedence, routing, independence, remediation, notification policies

Revision ID: 0008_governance_routing
Revises: 0007_email_outbox
Create Date: 2026-12-25 06:00:00.000000

New tables:

- ``identity_settings``      singleton holding the authoritative-source precedence order
- ``routing_settings``       singleton holding the default routes and independence switches
- ``self_approval_overrides`` the ledger of self-review override requests (one per reference)
- ``remediation_tasks``      one task per revoke, routed to a technician
- ``notification_policies``  who/what/when/why per event (seeded with the defaults)
- ``notification_templates`` editable subject/intro per event (seeded)
- ``reminder_states``        occurrence counter per (event, reference, recipient)
- ``notifications``          in-app rows behind the bell

New columns: ``identities.attribute_source_id`` + ``manager_locked``,
``data_sources.technician_identity_id``, campaign routing fields and the campaign-item
assignee / lock / reassignment / override fields.

SQLite cannot add a column with a REFERENCES clause through plain ``ALTER TABLE`` unless the
foreign-key enforcement is relaxed, and ``ALTER`` cannot add a UNIQUE constraint at all, so
the tables that gain constraints are rebuilt with ``batch_alter_table`` (render_as_batch).
Every step is guarded so a replayed migration (a database that already carries the tables, as
after ``Base.metadata.create_all``) is a no-op instead of a "table already exists" error.
"""

from __future__ import annotations

from datetime import datetime, timezone

import sqlalchemy as sa

from alembic import op

revision = "0008_governance_routing"
down_revision = "0007_email_outbox"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columns(table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(op.get_bind()).get_columns(table)}


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


TIMESTAMP_COLUMNS = (
    sa.Column("created_at", sa.DateTime(), nullable=False),
    sa.Column("updated_at", sa.DateTime(), nullable=False),
)


def _create_singletons(existing: set[str]) -> None:
    if "identity_settings" not in existing:
        op.create_table(
            "identity_settings",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("source_order", sa.JSON(), nullable=False),
            sa.Column("updated_by", sa.String(length=255), nullable=True),
            *TIMESTAMP_COLUMNS,
            sa.PrimaryKeyConstraint("id"),
        )
    if "routing_settings" not in existing:
        op.create_table(
            "routing_settings",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("default_revoke_route", sa.JSON(), nullable=False),
            sa.Column("default_approval_route", sa.JSON(), nullable=False),
            sa.Column("default_fulfilment_route", sa.JSON(), nullable=False),
            sa.Column(
                "default_technician_identity_id",
                sa.Integer(),
                sa.ForeignKey("identities.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("fallback_to_admins", sa.Boolean(), nullable=False),
            sa.Column("allow_self_review", sa.Boolean(), nullable=False),
            sa.Column("allow_on_behalf", sa.Boolean(), nullable=False),
            sa.Column("require_justification", sa.Boolean(), nullable=False),
            sa.Column("max_open_per_identity", sa.Integer(), nullable=False),
            sa.Column("updated_by", sa.String(length=255), nullable=True),
            *TIMESTAMP_COLUMNS,
            sa.PrimaryKeyConstraint("id"),
        )


def _create_ledgers(existing: set[str]) -> None:
    if "self_approval_overrides" not in existing:
        op.create_table(
            "self_approval_overrides",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("reference_type", sa.String(length=32), nullable=False),
            sa.Column("reference_id", sa.Integer(), nullable=False),
            sa.Column(
                "requested_for_identity_id",
                sa.Integer(),
                sa.ForeignKey("identities.id", ondelete="CASCADE"),
                nullable=True,
            ),
            sa.Column("reason", sa.Text(), nullable=False),
            sa.Column("status", sa.String(length=16), nullable=False),
            sa.Column("requested_by", sa.String(length=255), nullable=False),
            sa.Column("decided_by", sa.String(length=255), nullable=True),
            sa.Column("decided_at", sa.DateTime(), nullable=True),
            sa.Column("decision_note", sa.Text(), nullable=True),
            *TIMESTAMP_COLUMNS,
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint(
                "reference_type", "reference_id", name="uq_self_approval_override_ref"
            ),
        )
        op.create_index("ix_self_approval_overrides_status", "self_approval_overrides", ["status"])
        op.create_index(
            "ix_self_approval_overrides_requested_for",
            "self_approval_overrides",
            ["requested_for_identity_id"],
        )
    if "remediation_tasks" not in existing:
        op.create_table(
            "remediation_tasks",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("kind", sa.String(length=16), nullable=False),
            sa.Column(
                "campaign_id",
                sa.Integer(),
                sa.ForeignKey("campaigns.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "campaign_item_id",
                sa.Integer(),
                sa.ForeignKey("campaign_items.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "identity_id",
                sa.Integer(),
                sa.ForeignKey("identities.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "entitlement_id",
                sa.Integer(),
                sa.ForeignKey("entitlements.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "source_id",
                sa.Integer(),
                sa.ForeignKey("data_sources.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "assignee_identity_id",
                sa.Integer(),
                sa.ForeignKey("identities.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("route_used", sa.JSON(), nullable=False),
            sa.Column("status", sa.String(length=16), nullable=False),
            sa.Column("decided_by", sa.String(length=255), nullable=True),
            sa.Column("decided_at", sa.DateTime(), nullable=True),
            sa.Column("decided_comment", sa.Text(), nullable=True),
            sa.Column("done_by", sa.String(length=255), nullable=True),
            sa.Column("done_at", sa.DateTime(), nullable=True),
            sa.Column("done_note", sa.Text(), nullable=True),
            sa.Column("detected_at", sa.DateTime(), nullable=True),
            sa.Column("cancelled_by", sa.String(length=255), nullable=True),
            sa.Column("cancelled_at", sa.DateTime(), nullable=True),
            sa.Column("cancel_note", sa.Text(), nullable=True),
            sa.Column("verification", sa.String(length=16), nullable=False),
            sa.Column("last_verified_at", sa.DateTime(), nullable=True),
            *TIMESTAMP_COLUMNS,
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("campaign_item_id", name="uq_remediation_task_campaign_item"),
        )
        op.create_index("ix_remediation_tasks_campaign_id", "remediation_tasks", ["campaign_id"])
        op.create_index("ix_remediation_tasks_identity_id", "remediation_tasks", ["identity_id"])
        op.create_index(
            "ix_remediation_tasks_status_source",
            "remediation_tasks",
            ["status", "source_id"],
        )
        op.create_index(
            "ix_remediation_tasks_assignee_status",
            "remediation_tasks",
            ["assignee_identity_id", "status"],
        )
        op.create_index("ix_remediation_tasks_verification", "remediation_tasks", ["verification"])


def _create_notifications(existing: set[str]) -> None:
    if "notification_policies" not in existing:
        op.create_table(
            "notification_policies",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("event_key", sa.String(length=64), nullable=False),
            sa.Column("enabled", sa.Boolean(), nullable=False),
            sa.Column("repeat_every", sa.Integer(), nullable=False),
            sa.Column("repeat_unit", sa.String(length=16), nullable=False),
            sa.Column("max_repeats", sa.Integer(), nullable=True),
            sa.Column("escalate_after_repeats", sa.Integer(), nullable=True),
            sa.Column("subject", sa.String(length=255), nullable=False),
            sa.Column("intro_text", sa.Text(), nullable=False),
            *TIMESTAMP_COLUMNS,
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("event_key", name="uq_notification_policy_event_key"),
        )
        op.create_index(
            "ix_notification_policies_event_key", "notification_policies", ["event_key"]
        )
    if "notification_templates" not in existing:
        op.create_table(
            "notification_templates",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("event_key", sa.String(length=64), nullable=False),
            sa.Column("subject", sa.String(length=255), nullable=False),
            sa.Column("intro_text", sa.Text(), nullable=False),
            *TIMESTAMP_COLUMNS,
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("event_key", name="uq_notification_template_event_key"),
        )
        op.create_index(
            "ix_notification_templates_event_key", "notification_templates", ["event_key"]
        )
    if "reminder_states" not in existing:
        op.create_table(
            "reminder_states",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("event_key", sa.String(length=64), nullable=False),
            sa.Column("reference_type", sa.String(length=32), nullable=False),
            sa.Column("reference_id", sa.Integer(), nullable=False),
            sa.Column(
                "recipient_user_id",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("first_sent_at", sa.DateTime(), nullable=False),
            sa.Column("last_sent_at", sa.DateTime(), nullable=False),
            sa.Column("occurrence", sa.Integer(), nullable=False),
            sa.Column("next_due_at", sa.DateTime(), nullable=False),
            sa.Column("escalated_at", sa.DateTime(), nullable=True),
            sa.Column("closed_at", sa.DateTime(), nullable=True),
            sa.Column("meta", sa.JSON(), nullable=False),
            *TIMESTAMP_COLUMNS,
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint(
                "event_key",
                "reference_type",
                "reference_id",
                "recipient_user_id",
                name="uq_reminder_state_recipient",
            ),
        )
        op.create_index(
            "ix_reminder_states_open_next_due", "reminder_states", ["closed_at", "next_due_at"]
        )
        op.create_index("ix_reminder_states_recipient", "reminder_states", ["recipient_user_id"])
    if "notifications" not in existing:
        op.create_table(
            "notifications",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column(
                "user_id",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("kind", sa.String(length=64), nullable=False),
            sa.Column("title", sa.String(length=255), nullable=False),
            sa.Column("body", sa.Text(), nullable=False),
            sa.Column("reference_type", sa.String(length=32), nullable=True),
            sa.Column("reference_id", sa.String(length=64), nullable=True),
            sa.Column("link", sa.String(length=500), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("read_at", sa.DateTime(), nullable=True),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_notifications_user_read", "notifications", ["user_id", "read_at"])
        op.create_index("ix_notifications_user_id", "notifications", ["user_id"])


NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def _fk_column(
    name: str,
    target: str,
    *,
    ondelete: str = "SET NULL",
    nullable: bool = True,
    type_: Any = sa.Integer(),
) -> sa.Column:
    """A nullable FK column with an explicit constraint name (batch mode requires one)."""
    return sa.Column(
        name,
        type_,
        sa.ForeignKey(target, ondelete=ondelete, name=f"fk_{name}_{target.split('.')[0]}"),
        nullable=nullable,
    )


def _batch(table: str, columns: list[sa.Column], indexes: list[tuple[str, list[str]]]) -> None:
    """Add columns inside a batch (rebuild) block, so SQLite accepts the FK constraints.

    A rebuild reflects the existing table; SQLite leaves its constraints unnamed, so the
    reflected metadata needs a naming convention before the constraints can be re-created.
    The new FK columns carry explicit names for the same reason.
    """
    present = _columns(table)
    missing = [column for column in columns if column.name not in present]
    if not missing:
        return
    reflected = sa.Table(
        table,
        sa.MetaData(naming_convention=NAMING_CONVENTION),
        autoload_with=op.get_bind(),
    )
    with op.batch_alter_table(table, schema=None, copy_from=reflected) as batch_op:
        for column in missing:
            batch_op.add_column(column)
        for name, cols in indexes:
            batch_op.create_index(name, cols)


def _alter_existing_tables() -> None:
    _batch(
        "identities",
        [
            _fk_column("attribute_source_id", "data_sources.id"),
            sa.Column("manager_locked", sa.Boolean(), nullable=False, server_default="0"),
        ],
        [("ix_identities_attribute_source_id", ["attribute_source_id"])],
    )
    _batch(
        "data_sources",
        [_fk_column("technician_identity_id", "identities.id")],
        [],
    )
    _batch(
        "campaigns",
        [
            sa.Column("revoke_route", sa.JSON(), nullable=True),
            _fk_column("route_other_identity_id", "identities.id"),
            sa.Column("allow_self_review", sa.Boolean(), nullable=False, server_default="0"),
            sa.Column("reminder_policy", sa.JSON(), nullable=True),
        ],
        [],
    )
    _batch(
        "campaign_items",
        [
            _fk_column("assignee_identity_id", "identities.id"),
            sa.Column("self_review_locked", sa.Boolean(), nullable=False, server_default="0"),
            _fk_column("reassigned_from_identity_id", "identities.id"),
            sa.Column("reassigned_by", sa.String(length=255), nullable=True),
            sa.Column("reassigned_at", sa.DateTime(), nullable=True),
            sa.Column("reassignment_reason", sa.Text(), nullable=True),
            _fk_column("override_id", "self_approval_overrides.id"),
        ],
        [("ix_campaign_items_assignee", ["assignee_identity_id"])],
    )


def _seed_defaults(existing: set[str]) -> None:
    """Seed the singleton rows and the policy/template tables (idempotent)."""
    import json

    from app.models.notifications import default_policy

    bind = op.get_bind()
    now = _now()
    # Routing defaults — one row, created only when missing.
    if bind.execute(sa.text("SELECT COUNT(*) FROM routing_settings")).scalar() == 0:
        bind.execute(
            sa.text(
                "INSERT INTO routing_settings (id, default_revoke_route, default_approval_route, "
                "default_fulfilment_route, default_technician_identity_id, fallback_to_admins, "
                "allow_self_review, allow_on_behalf, require_justification, max_open_per_identity, "
                "updated_by, created_at, updated_at) VALUES "
                "(1, :revoke, :approval, :fulfilment, NULL, TRUE, FALSE, TRUE, FALSE, 5, 'system', :now, :now)"
            ),
            {
                "revoke": json.dumps(["technician", "source_owner", "administrator"]),
                "approval": json.dumps(["manager", "source_owner"]),
                "fulfilment": json.dumps(["technician", "administrator"]),
                "now": now,
            },
        )
    # Identity precedence — seeded on first boot from the authoritative sources in creation order.
    if bind.execute(sa.text("SELECT COUNT(*) FROM identity_settings")).scalar() == 0:
        rows = (
            bind.execute(
                sa.text("SELECT id FROM data_sources WHERE is_authoritative = TRUE ORDER BY id")
            )
            .scalars()
            .all()
        )
        bind.execute(
            sa.text(
                "INSERT INTO identity_settings (id, source_order, updated_by, created_at, updated_at) "
                "VALUES (1, :order, 'system', :now, :now)"
            ),
            {"order": json.dumps([int(row) for row in rows]), "now": now},
        )
    # Policies + templates: one row per event, only for events that have none yet.
    for event_key in (
        "certification_review_pending",
        "certification_overdue",
        "remediation_open",
        "reassignment",
        "self_approval_override_pending",
        "access_request_approval_pending",
        "access_request_fulfilment_pending",
    ):
        policy = default_policy(event_key)
        if (
            bind.execute(
                sa.text("SELECT COUNT(*) FROM notification_policies WHERE event_key = :key"),
                {"key": event_key},
            ).scalar()
            == 0
        ):
            bind.execute(
                sa.text(
                    "INSERT INTO notification_policies (event_key, enabled, repeat_every, "
                    "repeat_unit, max_repeats, escalate_after_repeats, subject, intro_text, "
                    "created_at, updated_at) VALUES (:key, :enabled, :every, :unit, :max, "
                    ":escalate, :subject, :intro, :now, :now)"
                ),
                {
                    "key": event_key,
                    "enabled": bool(policy["enabled"]),
                    "every": int(policy["repeat_every"]),
                    "unit": policy["repeat_unit"],
                    "max": policy["max_repeats"],
                    "escalate": policy["escalate_after_repeats"],
                    "subject": policy["subject"],
                    "intro": policy["intro_text"],
                    "now": now,
                },
            )
        if (
            bind.execute(
                sa.text("SELECT COUNT(*) FROM notification_templates WHERE event_key = :key"),
                {"key": event_key},
            ).scalar()
            == 0
        ):
            bind.execute(
                sa.text(
                    "INSERT INTO notification_templates (event_key, subject, intro_text, "
                    "created_at, updated_at) VALUES (:key, :subject, :intro, :now, :now)"
                ),
                {
                    "key": event_key,
                    "subject": policy["subject"],
                    "intro": policy["intro_text"],
                    "now": now,
                },
            )


def upgrade() -> None:
    existing = _tables()
    _create_singletons(existing)
    _create_ledgers(existing)
    _create_notifications(existing)
    _alter_existing_tables()
    _seed_defaults(existing)


def _drop_index_if_exists(index: str, table: str) -> None:
    indexes = {i["name"] for i in sa.inspect(op.get_bind()).get_indexes(table)}
    if index in indexes:
        op.drop_index(index, table_name=table)


def downgrade() -> None:
    existing = _tables()
    # Drop ``campaign_items``'s FK columns *before* the tables they reference: ``override_id``
    # points at ``self_approval_overrides``, and SQLite's batch table recreation reflects the FK
    # target, so it must still exist while the column is dropped. The index on ``assignee_identity_id``
    # must be dropped first, or the batch recreation recreates it against the dropped column.
    if "campaign_items" in existing:
        _drop_index_if_exists("ix_campaign_items_assignee", "campaign_items")
        with op.batch_alter_table("campaign_items") as batch:
            for column in (
                "override_id",
                "reassignment_reason",
                "reassigned_at",
                "reassigned_by",
                "reassigned_from_identity_id",
                "self_review_locked",
                "assignee_identity_id",
            ):
                batch.drop_column(column)
    for table in (
        "notifications",
        "reminder_states",
        "notification_templates",
        "notification_policies",
        "remediation_tasks",
        "self_approval_overrides",
        "routing_settings",
        "identity_settings",
    ):
        if table in existing:
            op.drop_table(table)
    with op.batch_alter_table("campaigns") as batch:
        for column in (
            "reminder_policy",
            "allow_self_review",
            "route_other_identity_id",
            "revoke_route",
        ):
            batch.drop_column(column)
    with op.batch_alter_table("data_sources") as batch:
        batch.drop_column("technician_identity_id")
    _drop_index_if_exists("ix_identities_attribute_source_id", "identities")
    with op.batch_alter_table("identities") as batch:
        batch.drop_column("manager_locked")
        batch.drop_column("attribute_source_id")
