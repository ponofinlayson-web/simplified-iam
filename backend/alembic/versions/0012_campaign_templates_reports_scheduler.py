"""Phase J: campaign templates/recurrence, scheduled reports, and the scheduler lease table

Revision ID: 0012_campaign_templates_reports_scheduler
Revises: 0011_sod_risk
Create Date: 2026-12-29 00:00:00.000000

New tables:

- ``campaign_templates``        reusable campaign definitions that start on a schedule
- ``campaign_template_runs``    one execution per (template, scheduled_for)
- ``scheduled_reports``         a report delivered on a cadence to a set of recipients
- ``report_runs``               one report execution (on demand or from a schedule)
- ``scheduler_leases``          per-job lease so a second process skips jobs it does not own

New columns on ``campaigns``: ``template_id`` / ``template_run_id`` (provenance) and
``reminder_days_before`` (a per-campaign reminder override; NULL = the global setting).

Every step is guarded so a replayed migration (a database that already carries the objects,
as after ``Base.metadata.create_all``) is a no-op instead of an error.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0012_campaign_templates_reports_scheduler"
down_revision = "0011_sod_risk"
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


def _columns(table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(op.get_bind()).get_columns(table)}


def _fk_column(name: str, target: str, *, ondelete: str = "SET NULL") -> sa.Column:
    """A nullable FK column with an explicit constraint name (batch mode requires one)."""
    return sa.Column(
        name,
        sa.Integer(),
        sa.ForeignKey(target, ondelete=ondelete, name=f"fk_{name}_{target.split('.')[0]}"),
        nullable=True,
    )


def _create_campaign_templates(existing: set[str]) -> None:
    if "campaign_templates" in existing:
        return
    op.create_table(
        "campaign_templates",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("scope", sa.JSON(), nullable=False),
        sa.Column("reviewer_mode", sa.String(length=16), nullable=False),
        _fk_column("reviewer_identity_id", "identities.id"),
        _fk_column("fallback_reviewer_identity_id", "identities.id"),
        sa.Column("due_in_days", sa.Integer(), nullable=False),
        sa.Column("reminder_days_before", sa.JSON(), nullable=True),
        sa.Column("on_due", sa.String(length=16), nullable=False),
        sa.Column("recurrence", sa.String(length=16), nullable=False),
        sa.Column("recurrence_day", sa.Integer(), nullable=True),
        sa.Column("start_enabled", sa.Boolean(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("next_run_at", sa.DateTime(), nullable=True),
        sa.Column("last_run_at", sa.DateTime(), nullable=True),
        sa.Column("created_by", sa.String(length=255), nullable=True),
        *TIMESTAMP_COLUMNS,
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name", name="uq_campaign_templates_name"),
    )
    op.create_index(
        "ix_campaign_templates_reviewer_identity_id",
        "campaign_templates",
        ["reviewer_identity_id"],
    )


def _create_campaign_template_runs(existing: set[str]) -> None:
    if "campaign_template_runs" in existing:
        return
    op.create_table(
        "campaign_template_runs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "template_id",
            sa.Integer(),
            sa.ForeignKey(
                "campaign_templates.id",
                ondelete="CASCADE",
                name="fk_campaign_template_runs_template_id_campaign_templates",
            ),
            nullable=False,
        ),
        sa.Column("scheduled_for", sa.DateTime(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("summary", sa.JSON(), nullable=False),
        *TIMESTAMP_COLUMNS,
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "template_id", "scheduled_for", name="uq_campaign_template_run_scheduled"
        ),
    )
    op.create_index(
        "ix_campaign_template_runs_template",
        "campaign_template_runs",
        ["template_id"],
    )


def _create_scheduled_reports(existing: set[str]) -> None:
    if "scheduled_reports" in existing:
        return
    op.create_table(
        "scheduled_reports",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("report_key", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("cadence", sa.String(length=16), nullable=False),
        sa.Column("weekday", sa.Integer(), nullable=True),
        sa.Column("day_of_month", sa.Integer(), nullable=True),
        sa.Column("time_of_day", sa.String(length=5), nullable=False),
        sa.Column("recipient_user_ids", sa.JSON(), nullable=False),
        sa.Column("extra_recipients", sa.JSON(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("next_run_at", sa.DateTime(), nullable=True),
        sa.Column("last_run_at", sa.DateTime(), nullable=True),
        sa.Column("created_by", sa.String(length=255), nullable=True),
        *TIMESTAMP_COLUMNS,
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_scheduled_reports_report_key", "scheduled_reports", ["report_key"])


def _create_report_runs(existing: set[str]) -> None:
    if "report_runs" in existing:
        return
    op.create_table(
        "report_runs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("report_key", sa.String(length=64), nullable=False),
        sa.Column(
            "schedule_id",
            sa.Integer(),
            sa.ForeignKey(
                "scheduled_reports.id",
                ondelete="SET NULL",
                name="fk_report_runs_schedule_id_scheduled_reports",
            ),
            nullable=True,
        ),
        sa.Column("requested_by", sa.String(length=255), nullable=True),
        sa.Column("scheduled_for", sa.DateTime(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("file_path", sa.String(length=500), nullable=True),
        sa.Column("file_size", sa.Integer(), nullable=False),
        sa.Column("error", sa.String(length=2000), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("schedule_id", "scheduled_for", name="uq_report_run_scheduled"),
    )
    op.create_index("ix_report_runs_report_key", "report_runs", ["report_key"])
    op.create_index("ix_report_runs_status", "report_runs", ["status"])


def _create_scheduler_leases(existing: set[str]) -> None:
    if "scheduler_leases" in existing:
        return
    op.create_table(
        "scheduler_leases",
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("holder", sa.String(length=64), nullable=True),
        sa.Column("acquired_at", sa.DateTime(), nullable=True),
        sa.Column("expires_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("name"),
    )


def _alter_campaigns() -> None:
    missing = {
        "template_id",
        "template_run_id",
        "reminder_days_before",
    } - _columns("campaigns")
    if not missing:
        return
    reflected = sa.Table(
        "campaigns",
        sa.MetaData(naming_convention=NAMING_CONVENTION),
        autoload_with=op.get_bind(),
    )
    with op.batch_alter_table("campaigns", copy_from=reflected) as batch_op:
        if "template_id" in missing:
            batch_op.add_column(
                sa.Column(
                    "template_id",
                    sa.Integer(),
                    sa.ForeignKey(
                        "campaign_templates.id",
                        ondelete="SET NULL",
                        name="fk_campaigns_template_id_campaign_templates",
                    ),
                    nullable=True,
                )
            )
        if "template_run_id" in missing:
            batch_op.add_column(
                sa.Column(
                    "template_run_id",
                    sa.Integer(),
                    sa.ForeignKey(
                        "campaign_template_runs.id",
                        ondelete="SET NULL",
                        name="fk_campaigns_template_run_id_campaign_template_runs",
                    ),
                    nullable=True,
                )
            )
        if "reminder_days_before" in missing:
            batch_op.add_column(sa.Column("reminder_days_before", sa.JSON(), nullable=True))
    # Indexes are created outside batch mode (SQLite cannot create some indexes in a batch).
    if "template_id" in missing:
        op.create_index("ix_campaigns_template_id", "campaigns", ["template_id"])
    if "template_run_id" in missing:
        op.create_index("ix_campaigns_template_run_id", "campaigns", ["template_run_id"])


def upgrade() -> None:
    existing = _tables()
    _create_campaign_templates(existing)
    _create_campaign_template_runs(existing)
    _create_scheduled_reports(existing)
    _create_report_runs(existing)
    _create_scheduler_leases(existing)
    _alter_campaigns()


def downgrade() -> None:
    existing = _tables()
    if "campaigns" in existing:
        # The two provenance indexes are created *outside* batch mode in ``_alter_campaigns``
        # (SQLite cannot create a ForeignKey column index inside a batch), so the batch table
        # recreation would otherwise try to recreate them against the columns it is dropping.
        indexes = {index["name"] for index in sa.inspect(op.get_bind()).get_indexes("campaigns")}
        for index in ("ix_campaigns_template_id", "ix_campaigns_template_run_id"):
            if index in indexes:
                op.drop_index(index, table_name="campaigns")
        with op.batch_alter_table("campaigns") as batch_op:
            batch_op.drop_column("reminder_days_before")
            batch_op.drop_column("template_run_id")
            batch_op.drop_column("template_id")
    for table in (
        "scheduler_leases",
        "report_runs",
        "scheduled_reports",
        "campaign_template_runs",
        "campaign_templates",
    ):
        if table in existing:
            op.drop_table(table)
