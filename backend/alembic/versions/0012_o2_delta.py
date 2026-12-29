"""Phase O2: per-source delta aggregation state.

Revision ID: 0012_o2_delta
Revises: 0011_sod_risk
Create Date: 2026-12-29 12:00:00.000000

New table:

- ``source_delta_states``   one row per directory source holding the Entra delta link(s) or
  the LDAP high-water watermark / DirSync cookie, plus the mechanism and last-seen time.

Phase-scoped revision id (``0012_o2_delta``) so it does not collide with the parallel
Phase J / Phase K tracks, which each claim their own ``0012`` from ``0011_sod_risk``; the
chain is reconciled when those branches rejoin.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0012_o2_delta"
down_revision = "0012_campaign_templates_reports_scheduler"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    if "source_delta_states" in _tables():
        return
    op.create_table(
        "source_delta_states",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "source_id",
            sa.Integer(),
            sa.ForeignKey("data_sources.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("users_delta_link", sa.Text(), nullable=True),
        sa.Column("groups_delta_link", sa.Text(), nullable=True),
        sa.Column("watermark", sa.Text(), nullable=True),
        sa.Column("cookie", sa.Text(), nullable=True),
        sa.Column("mechanism", sa.String(length=32), nullable=True),
        sa.Column("seen_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("source_id", name="uq_source_delta_states_source_id"),
    )
    op.create_index("ix_source_delta_states_source_id", "source_delta_states", ["source_id"])


def downgrade() -> None:
    if "source_delta_states" in _tables():
        op.drop_table("source_delta_states")
