"""ldap source type and pass-through auth fields

Revision ID: 0002_ldap_pta
Revises: 0001_initial
Create Date: 2026-12-24 01:05:00.000000

"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002_ldap_pta"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("identity_profiles", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("pta_username_attr", sa.String(length=255), nullable=True)
        )


def downgrade() -> None:
    with op.batch_alter_table("identity_profiles", schema=None) as batch_op:
        batch_op.drop_column("pta_username_attr")
