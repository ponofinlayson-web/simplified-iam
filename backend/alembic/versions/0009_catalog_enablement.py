"""Phase F2: per-vendor enablement and tenant-defined custom roles

Revision ID: 0009_catalog_enablement
Revises: 0008_governance_routing
Create Date: 2026-12-25 12:00:00.000000

New columns:

- ``catalog_vendors.enabled``   nullable bool (indexed). The loader fills it from the shipped
  ``enabled_by_default`` the first time it sees a vendor, so an existing tenant's choice is
  never overwritten by a reload.
- ``catalog_roles.origin``       ``native`` (shipped) or ``custom`` (tenant-created), default
  ``native``, indexed; plus ``created_by`` / ``created_at`` / ``updated_at`` for custom roles.

Both tables gain only nullable or defaulted columns and indexes, so plain ``ALTER TABLE ... ADD
COLUMN`` works on SQLite and PostgreSQL alike. The migration re-runs the application's loader
(same code path as migration 0006 and ``POST /api/catalog/reload``) so the five F2 vendors are
seeded, every vendor gets its ``enabled`` value, and ``catalog_meta.role_count`` reflects only
enabled vendors. Each step is guarded, so a database that already carries the columns (as after
``Base.metadata.create_all``) is a no-op instead of an error.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op
from sqlalchemy.orm import Session

revision = "0009_catalog_enablement"
down_revision = "0008_governance_routing"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columns(table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(op.get_bind()).get_columns(table)}


def _indexes(table: str) -> set[str]:
    return {index["name"] for index in sa.inspect(op.get_bind()).get_indexes(table)}


def _add_column(table: str, column: sa.Column) -> None:
    if column.name not in _columns(table):
        op.add_column(table, column)


def _create_index(table: str, name: str, columns: list[str]) -> None:
    if name not in _indexes(table):
        op.create_index(name, table, columns)


def upgrade() -> None:
    existing = _tables()
    if "catalog_vendors" in existing:
        _add_column("catalog_vendors", sa.Column("enabled", sa.Boolean(), nullable=True))
        _create_index("catalog_vendors", "ix_catalog_vendors_enabled", ["enabled"])
    if "catalog_roles" in existing:
        _add_column(
            "catalog_roles", sa.Column("origin", sa.String(length=16), nullable=False, server_default="native")
        )
        _add_column("catalog_roles", sa.Column("created_by", sa.String(length=255), nullable=True))
        _add_column("catalog_roles", sa.Column("created_at", sa.DateTime(), nullable=True))
        _add_column("catalog_roles", sa.Column("updated_at", sa.DateTime(), nullable=True))
        _create_index("catalog_roles", "ix_catalog_roles_origin", ["origin"])
    if "catalog_vendors" in existing and "catalog_roles" in existing:
        _seed_catalog()


def _seed_catalog() -> None:
    """Re-run the application's loader: seeds the F2 vendors and every vendor's ``enabled``."""
    from app.services.catalog.loader import load_catalog_sync

    session = Session(bind=op.get_bind())
    try:
        load_catalog_sync(session, actor="migration")
        # Flush only (see 0006): the alembic transaction owns the commit.
        session.flush()
    finally:
        session.close()


def downgrade() -> None:
    existing = _tables()
    if "catalog_roles" in existing:
        if "ix_catalog_roles_origin" in _indexes("catalog_roles"):
            op.drop_index("ix_catalog_roles_origin", table_name="catalog_roles")
        with op.batch_alter_table("catalog_roles") as batch:
            for column in ("origin", "created_by", "created_at", "updated_at"):
                if column in _columns("catalog_roles"):
                    batch.drop_column(column)
    if "catalog_vendors" in existing:
        if "ix_catalog_vendors_enabled" in _indexes("catalog_vendors"):
            op.drop_index("ix_catalog_vendors_enabled", table_name="catalog_vendors")
        with op.batch_alter_table("catalog_vendors") as batch:
            if "enabled" in _columns("catalog_vendors"):
                batch.drop_column("enabled")
