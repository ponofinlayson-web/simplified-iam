"""users.last_login_at for the users & roles screen

Revision ID: 0005_user_last_login
Revises: 0004_campaigns
Create Date: 2026-12-24 22:10:00.000000

"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0005_user_last_login"
down_revision = "0004_campaigns"
branch_labels = None
depends_on = None


def _has_last_login() -> bool:
    bind = op.get_bind()
    columns = [col["name"] for col in sa.inspect(bind).get_columns("users")]
    return "last_login_at" in columns


def upgrade() -> None:
    # `Base.metadata.create_all` in tests may already have added the column; a replayed
    # migration must not fail with "duplicate column".
    if not _has_last_login():
        op.add_column("users", sa.Column("last_login_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    if _has_last_login():
        op.drop_column("users", "last_login_at")
