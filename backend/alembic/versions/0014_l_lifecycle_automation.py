"""Phase L: lifecycle events + bounded automation rules.

Revision ID: 0014_l_lifecycle_automation
Revises: 0013_k_email_rules
Create Date: 2026-12-29 22:00:00.000000

New tables:

- ``lifecycle_events``  the typed event log derived from sync diffs (unique ``dedupe_key``)
- ``automation_rules``  one bounded rule (event_type / condition / action, all fixed enums)
- ``automation_runs``    the fire-once ledger (unique ``event_id``)

Seed: the ``lifecycle_event`` notification policy/template row (so a rule's ``notify`` action
always has a K template to send through).

Every step is guarded so a replayed migration (a database that already carries the objects, as
after ``Base.metadata.create_all``) is a no-op instead of an error.
"""

from __future__ import annotations

from datetime import UTC, datetime

import sqlalchemy as sa

from alembic import op

revision = "0014_l_lifecycle_automation"
down_revision = "0013_k_email_rules"
branch_labels = None
depends_on = None

TIMESTAMP_COLUMNS = (
    sa.Column("created_at", sa.DateTime(), nullable=False),
    sa.Column("updated_at", sa.DateTime(), nullable=False),
)

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _create_lifecycle_events(existing: set[str]) -> None:
    if "lifecycle_events" in existing:
        return
    op.create_table(
        "lifecycle_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "identity_id",
            sa.Integer(),
            sa.ForeignKey(
                "identities.id",
                ondelete="CASCADE",
                name="fk_lifecycle_events_identity_id_identities",
            ),
            nullable=False,
        ),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column(
            "source_id",
            sa.Integer(),
            sa.ForeignKey(
                "data_sources.id",
                ondelete="SET NULL",
                name="fk_lifecycle_events_source_id_data_sources",
            ),
            nullable=True,
        ),
        sa.Column(
            "sync_run_id",
            sa.Integer(),
            sa.ForeignKey(
                "sync_runs.id",
                ondelete="SET NULL",
                name="fk_lifecycle_events_sync_run_id_sync_runs",
            ),
            nullable=True,
        ),
        sa.Column(
            "account_id",
            sa.Integer(),
            sa.ForeignKey(
                "accounts.id",
                ondelete="SET NULL",
                name="fk_lifecycle_events_account_id_accounts",
            ),
            nullable=True,
        ),
        sa.Column(
            "entitlement_id",
            sa.Integer(),
            sa.ForeignKey(
                "entitlements.id",
                ondelete="SET NULL",
                name="fk_lifecycle_events_entitlement_id_entitlements",
            ),
            nullable=True,
        ),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(), nullable=False),
        sa.Column("dedupe_key", sa.String(length=40), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_lifecycle_events_type_occurred", "lifecycle_events", ["event_type", "occurred_at"]
    )
    op.create_index(
        "ix_lifecycle_events_identity_type", "lifecycle_events", ["identity_id", "event_type"]
    )
    op.create_index("ix_lifecycle_events_identity_id", "lifecycle_events", ["identity_id"])
    op.create_index("ix_lifecycle_events_event_type", "lifecycle_events", ["event_type"])
    op.create_index(
        "ix_lifecycle_events_dedupe_key", "lifecycle_events", ["dedupe_key"], unique=True
    )


def _create_automation_rules(existing: set[str]) -> None:
    if "automation_rules" in existing:
        return
    op.create_table(
        "automation_rules",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=True),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("condition", sa.String(length=32), nullable=False),
        sa.Column("condition_value", sa.JSON(), nullable=True),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("action_config", sa.JSON(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        *TIMESTAMP_COLUMNS,
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_automation_rules_event_enabled", "automation_rules", ["event_type", "enabled"]
    )
    op.create_index("ix_automation_rules_event_type", "automation_rules", ["event_type"])


def _create_automation_runs(existing: set[str]) -> None:
    if "automation_runs" in existing:
        return
    op.create_table(
        "automation_runs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "event_id",
            sa.Integer(),
            sa.ForeignKey(
                "lifecycle_events.id",
                ondelete="CASCADE",
                name="fk_automation_runs_event_id_lifecycle_events",
            ),
            nullable=False,
        ),
        sa.Column(
            "rule_id",
            sa.Integer(),
            sa.ForeignKey(
                "automation_rules.id",
                ondelete="SET NULL",
                name="fk_automation_runs_rule_id_automation_rules",
            ),
            nullable=True,
        ),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("result", sa.JSON(), nullable=False),
        sa.Column("fired_at", sa.DateTime(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        *TIMESTAMP_COLUMNS,
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("event_id", name="uq_automation_runs_event_id"),
    )
    op.create_index("ix_automation_runs_event_id", "automation_runs", ["event_id"])


def _seed_default_rules() -> None:
    """Seed the three default automation rules (idempotent: only when the table is empty)."""
    from app.models.automation import DEFAULT_AUTOMATION_RULES

    bind = op.get_bind()
    if bind.execute(sa.text("SELECT COUNT(*) FROM automation_rules")).scalar() > 0:
        return
    now = _now()
    rules = sa.table(
        "automation_rules",
        sa.column("name", sa.String()),
        sa.column("event_type", sa.String()),
        sa.column("condition", sa.String()),
        sa.column("condition_value", sa.JSON()),
        sa.column("action", sa.String()),
        sa.column("action_config", sa.JSON()),
        sa.column("enabled", sa.Boolean()),
        sa.column("created_at", sa.DateTime()),
        sa.column("updated_at", sa.DateTime()),
    )
    op.bulk_insert(
        rules,
        [
            {
                "name": f"Default {event_type} rule",
                "event_type": event_type,
                "condition": "always",
                "condition_value": None,
                "action": action,
                "action_config": action_config,
                "enabled": True,
                "created_at": now,
                "updated_at": now,
            }
            for event_type, action, action_config in DEFAULT_AUTOMATION_RULES
        ],
    )


def _seed_lifecycle_policy() -> None:
    """Seed the ``lifecycle_event`` notification policy/template row (idempotent)."""
    from app.models.notifications import default_intro, default_policy, default_subject

    bind = op.get_bind()
    now = _now()
    if (
        bind.execute(
            sa.text(
                "SELECT COUNT(*) FROM notification_policies WHERE event_key = 'lifecycle_event'"
            )
        ).scalar()
        == 0
    ):
        policy = default_policy("lifecycle_event")
        bind.execute(
            sa.text(
                "INSERT INTO notification_policies (event_key, enabled, repeat_every, "
                "repeat_unit, max_repeats, escalate_after_repeats, subject, intro_text, "
                "digest, repeat_while_pending_gt, created_at, updated_at) VALUES (:key, :enabled, "
                ":every, :unit, :max, :escalate, :subject, :intro, :digest, :pending, :now, :now)"
            ),
            {
                "key": "lifecycle_event",
                "enabled": bool(policy["enabled"]),
                "every": int(policy["repeat_every"]),
                "unit": policy["repeat_unit"],
                "max": policy["max_repeats"],
                "escalate": policy["escalate_after_repeats"],
                "subject": policy["subject"],
                "intro": policy["intro_text"],
                "digest": False,
                "pending": 0,
                "now": now,
            },
        )
    if (
        bind.execute(
            sa.text(
                "SELECT COUNT(*) FROM notification_templates WHERE event_key = 'lifecycle_event'"
            )
        ).scalar()
        == 0
    ):
        bind.execute(
            sa.text(
                "INSERT INTO notification_templates (event_key, subject, intro_text, created_at, "
                "updated_at) VALUES ('lifecycle_event', :subject, :intro, :now, :now)"
            ),
            {
                "subject": default_subject("lifecycle_event"),
                "intro": default_intro("lifecycle_event"),
                "now": now,
            },
        )


def _make_remediation_entitlement_nullable() -> None:
    """Phase L ``review``/leaver ``remove`` tasks name no entitlement, so the column must
    accept ``NULL``. ``0008`` created it NOT NULL and ``0010`` documented it nullable without
    actually altering it, so a migrated DB still rejects ``NULL`` while a create_all DB (tests)
    is already nullable. Only alter when the live column is not."""
    if "remediation_tasks" not in _tables():
        return
    column = next(
        (
            c
            for c in sa.inspect(op.get_bind()).get_columns("remediation_tasks")
            if c["name"] == "entitlement_id"
        ),
        None,
    )
    if column is None or column.get("nullable"):
        return
    reflected = sa.Table(
        "remediation_tasks",
        sa.MetaData(naming_convention=NAMING_CONVENTION),
        autoload_with=op.get_bind(),
    )
    with op.batch_alter_table("remediation_tasks", copy_from=reflected) as batch_op:
        batch_op.alter_column("entitlement_id", existing_type=sa.Integer(), nullable=True)


def upgrade() -> None:
    existing = _tables()
    _create_lifecycle_events(existing)
    _create_automation_rules(existing)
    _create_automation_runs(existing)
    _make_remediation_entitlement_nullable()
    _seed_lifecycle_policy()
    _seed_default_rules()


def downgrade() -> None:
    existing = _tables()
    for table in ("automation_runs", "automation_rules", "lifecycle_events"):
        if table in existing:
            op.drop_table(table)
    bind = op.get_bind()
    for table in ("notification_templates", "notification_policies"):
        if table in existing:
            bind.execute(sa.text(f"DELETE FROM {table} WHERE event_key = 'lifecycle_event'"))
