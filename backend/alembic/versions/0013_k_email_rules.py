"""Phase K: email templates & notification rules — scoped overrides, digest, branding.

Revision ID: 0013_k_email_rules
Revises: 0012_campaign_templates_reports_scheduler
Create Date: 2026-12-29 12:00:00.000000

New tables:

- ``notification_rules``  scoped overrides (event + scope + extra recipients + template override)
- ``email_branding``      the optional brand look (signature / logo / colour) singleton

New columns on ``notification_policies``: ``digest`` (bool, default false) and
``repeat_while_pending_gt`` (int, default 0 — stop repeating a reference once its pending count
is <= N; 0 = today's behaviour).

Every step is guarded so a replayed migration (a database that already carries the objects, as
after ``Base.metadata.create_all``) is a no-op instead of an error.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0013_k_email_rules"
down_revision = "0012_campaign_templates_reports_scheduler"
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


def _create_notification_rules(existing: set[str]) -> None:
    if "notification_rules" in existing:
        return
    op.create_table(
        "notification_rules",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=True),
        sa.Column("event_key", sa.String(length=64), nullable=False),
        sa.Column("scope_kind", sa.String(length=32), nullable=False),
        sa.Column(
            "source_id",
            sa.Integer(),
            sa.ForeignKey("data_sources.id", ondelete="CASCADE", name="fk_notification_rules_source_id_data_sources"),
            nullable=True,
        ),
        sa.Column(
            "access_profile_id",
            sa.Integer(),
            sa.ForeignKey(
                "access_profiles.id",
                ondelete="CASCADE",
                name="fk_notification_rules_access_profile_id_access_profiles",
            ),
            nullable=True,
        ),
        sa.Column("extra_recipients", sa.JSON(), nullable=False),
        sa.Column("subject", sa.String(length=255), nullable=True),
        sa.Column("intro_text", sa.Text(), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        *TIMESTAMP_COLUMNS,
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_notification_rules_event_scope", "notification_rules", ["event_key", "scope_kind"]
    )
    op.create_index("ix_notification_rules_event_key", "notification_rules", ["event_key"])


def _create_email_branding(existing: set[str]) -> None:
    if "email_branding" in existing:
        return
    op.create_table(
        "email_branding",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("signature", sa.Text(), nullable=True),
        sa.Column("logo_url", sa.String(length=500), nullable=True),
        sa.Column("logo_alt", sa.String(length=120), nullable=True),
        sa.Column("brand_color", sa.String(length=7), nullable=True),
        sa.Column("updated_by", sa.String(length=255), nullable=True),
        *TIMESTAMP_COLUMNS,
        sa.PrimaryKeyConstraint("id"),
    )


def _alter_notification_policies() -> None:
    """Add the Phase K policy columns (batch mode: SQLite)."""
    missing = {"digest", "repeat_while_pending_gt"} - _columns("notification_policies")
    if not missing:
        return
    reflected = sa.Table(
        "notification_policies",
        sa.MetaData(naming_convention=NAMING_CONVENTION),
        autoload_with=op.get_bind(),
    )
    with op.batch_alter_table("notification_policies", copy_from=reflected) as batch_op:
        if "digest" in missing:
            batch_op.add_column(
                sa.Column("digest", sa.Boolean(), nullable=False, server_default="0")
            )
        if "repeat_while_pending_gt" in missing:
            batch_op.add_column(
                sa.Column("repeat_while_pending_gt", sa.Integer(), nullable=False, server_default="0")
            )


def upgrade() -> None:
    existing = _tables()
    _create_notification_rules(existing)
    _create_email_branding(existing)
    _alter_notification_policies()


def downgrade() -> None:
    existing = _tables()
    if "notification_policies" in existing:
        with op.batch_alter_table("notification_policies") as batch_op:
            batch_op.drop_column("repeat_while_pending_gt")
            batch_op.drop_column("digest")
    for table in ("email_branding", "notification_rules"):
        if table in existing:
            op.drop_table(table)
