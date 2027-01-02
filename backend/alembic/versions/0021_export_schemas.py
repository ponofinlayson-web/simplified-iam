"""Verified export schemas: staged, admin-editable vendor export schemas.

Revision ID: 0021_export_schemas
Revises: 0020_p_stages_evidence
Create Date: 2027-01-02 12:00:00.000000

New table:

- ``source_export_schemas``  one row per Role Catalog vendor: the shipped verified
  user-access export schema (``shipped``) and the staged copy administrators edit
  (``columns``). Seeded here through the same idempotent loader the app uses.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.orm import Session

from app.services.export_schemas import load_export_schemas_sync

revision = "0021_export_schemas"
down_revision = "0020_p_stages_evidence"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    if "source_export_schemas" not in _tables():
        op.create_table(
            "source_export_schemas",
            sa.Column("code", sa.String(length=64), nullable=False),
            sa.Column("vendor", sa.String(length=120), nullable=False),
            sa.Column("product", sa.String(length=120), nullable=False),
            sa.Column("export_name", sa.String(length=255), nullable=False),
            sa.Column("format", sa.String(length=16), nullable=False),
            sa.Column("delimiter", sa.String(length=4), nullable=False),
            sa.Column("docs_url", sa.String(length=1024), nullable=False),
            sa.Column("reviewed_at", sa.String(length=10), nullable=False),
            sa.Column("confidence", sa.String(length=16), nullable=False),
            sa.Column("notes", sa.JSON(), nullable=False),
            sa.Column("sources", sa.JSON(), nullable=False),
            sa.Column("shipped", sa.JSON(), nullable=False),
            sa.Column("columns", sa.JSON(), nullable=False),
            sa.Column("loaded_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_by", sa.String(length=255), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
            sa.PrimaryKeyConstraint("code"),
        )
        # Seed through the same idempotent loader the application uses (catalog pattern).
        session = Session(bind=op.get_bind())
        try:
            load_export_schemas_sync(session)
            session.commit()
        finally:
            session.close()


def downgrade() -> None:
    if "source_export_schemas" in _tables():
        op.drop_table("source_export_schemas")
