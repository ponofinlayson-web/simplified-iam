"""audit chain head for compare-and-swap appends

Revision ID: 0003_audit_chain_head
Revises: 0002_ldap_pta
Create Date: 2026-12-24 21:20:00.000000

"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0003_audit_chain_head"
down_revision = "0002_ldap_pta"
branch_labels = None
depends_on = None

GENESIS = "0" * 64


def upgrade() -> None:
    op.create_table(
        "audit_chain_head",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("head_hash", sa.String(length=64), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    # Seed from the existing chain tail so an upgraded deployment keeps verifying. A single
    # INSERT ... SELECT stays correct whether the audit table is empty or holds years of rows.
    op.execute(
        sa.text(
            "INSERT INTO audit_chain_head (id, head_hash) "
            "SELECT 1, COALESCE((SELECT hash FROM audit_entries ORDER BY id DESC LIMIT 1), :genesis) "
            "WHERE NOT EXISTS (SELECT 1 FROM audit_chain_head WHERE id = 1)"
        ).bindparams(genesis=GENESIS)
    )


def downgrade() -> None:
    op.drop_table("audit_chain_head")
