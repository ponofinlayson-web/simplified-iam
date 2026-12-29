"""SaaS role catalog: shipped vendors/roles, overrides, entitlement links, settings, meta

Revision ID: 0006_role_catalog
Revises: 0005_user_last_login
Create Date: 2026-12-24 23:30:00.000000

The tables are created here and seeded from the shipped JSON files through the same
idempotent loader the application uses (``app/services/catalog/loader.load_catalog_sync``),
so an upgraded deployment and a freshly created one end up with identical rows.

Every step is guarded so a replayed migration (a database that already carries the tables,
as after ``Base.metadata.create_all``) is a no-op instead of a "table already exists" error.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.orm import Session

revision = "0006_role_catalog"
down_revision = "0005_user_last_login"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    existing = _tables()
    if "catalog_vendors" not in existing:
        op.create_table(
            "catalog_vendors",
            sa.Column("code", sa.String(length=64), nullable=False),
            sa.Column("vendor", sa.String(length=120), nullable=False),
            sa.Column("product", sa.String(length=120), nullable=False),
            sa.Column("docs_url", sa.String(length=1024), nullable=False),
            sa.Column("description_license", sa.String(length=32), nullable=False),
            sa.Column("license_note", sa.Text(), nullable=False),
            sa.Column("reviewed_at", sa.String(length=10), nullable=False),
            sa.Column("role_count", sa.Integer(), nullable=False),
            sa.Column("privileged_count", sa.Integer(), nullable=False),
            # F2 columns: the application loader this migration runs maps the current model, so the
            # tables must already carry them (migration 0009 adds them to pre-F2 databases).
            sa.Column("enabled", sa.Boolean(), nullable=True),
            sa.PrimaryKeyConstraint("code"),
        )
        op.create_index("ix_catalog_vendors_enabled", "catalog_vendors", ["enabled"])
    if "catalog_roles" not in existing:
        op.create_table(
            "catalog_roles",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("vendor_code", sa.String(length=64), nullable=False),
            sa.Column("key", sa.String(length=128), nullable=False),
            sa.Column("origin", sa.String(length=16), nullable=False, server_default="native"),
            sa.Column("name", sa.String(length=255), nullable=False),
            sa.Column("description", sa.Text(), nullable=False),
            sa.Column("summary", sa.Text(), nullable=True),
            sa.Column("category", sa.String(length=64), nullable=False),
            sa.Column("tier", sa.String(length=16), nullable=False),
            sa.Column("privileged", sa.Boolean(), nullable=True),
            sa.Column("privileged_basis", sa.String(length=32), nullable=True),
            sa.Column("privileged_detail", sa.Text(), nullable=True),
            sa.Column("rationale", sa.Text(), nullable=True),
            sa.Column("is_default", sa.Boolean(), nullable=False),
            sa.Column("source_url", sa.String(length=1024), nullable=False),
            sa.Column("attributes", sa.JSON(), nullable=False),
            sa.Column("actions", sa.JSON(), nullable=False),
            sa.Column("retired_at", sa.DateTime(), nullable=True),
            sa.Column("created_by", sa.String(length=255), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.Column("updated_at", sa.DateTime(), nullable=True),
            sa.ForeignKeyConstraint(
                ["vendor_code"], ["catalog_vendors.code"], ondelete="CASCADE"
            ),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("vendor_code", "key", name="uq_catalog_role_vendor_key"),
        )
        with op.batch_alter_table("catalog_roles", schema=None) as batch_op:
            batch_op.create_index("ix_catalog_roles_vendor", ["vendor_code"])
            batch_op.create_index("ix_catalog_roles_privileged", ["privileged"])
            batch_op.create_index("ix_catalog_roles_origin", ["origin"])
    if "catalog_role_overrides" not in existing:
        op.create_table(
            "catalog_role_overrides",
            sa.Column("catalog_role_id", sa.Integer(), nullable=False),
            sa.Column("privileged", sa.Boolean(), nullable=True),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("updated_by", sa.String(length=255), nullable=True),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.ForeignKeyConstraint(
                ["catalog_role_id"], ["catalog_roles.id"], ondelete="CASCADE"
            ),
            sa.PrimaryKeyConstraint("catalog_role_id"),
        )
    if "entitlement_catalog_links" not in existing:
        op.create_table(
            "entitlement_catalog_links",
            sa.Column("entitlement_id", sa.Integer(), nullable=False),
            sa.Column("catalog_role_id", sa.Integer(), nullable=False),
            sa.Column("link_method", sa.String(length=16), nullable=False),
            sa.Column("confidence", sa.Float(), nullable=False),
            sa.Column("created_by", sa.String(length=255), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("dismissed", sa.Boolean(), nullable=False),
            sa.ForeignKeyConstraint(
                ["entitlement_id"], ["entitlements.id"], ondelete="CASCADE"
            ),
            sa.ForeignKeyConstraint(
                ["catalog_role_id"], ["catalog_roles.id"], ondelete="CASCADE"
            ),
            sa.PrimaryKeyConstraint("entitlement_id"),
        )
        with op.batch_alter_table("entitlement_catalog_links", schema=None) as batch_op:
            batch_op.create_index("ix_entcl_role", ["catalog_role_id"])
    if "catalog_settings" not in existing:
        op.create_table(
            "catalog_settings",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("auto_link_enabled", sa.Boolean(), nullable=False),
            sa.Column("sync_privileged", sa.Boolean(), nullable=False),
            sa.Column("naming_patterns", sa.JSON(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )
    if "catalog_meta" not in existing:
        op.create_table(
            "catalog_meta",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("version", sa.String(length=32), nullable=False),
            sa.Column("loaded_at", sa.DateTime(), nullable=False),
            sa.Column("role_count", sa.Integer(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )
    op.execute(
        sa.text(
            "INSERT INTO catalog_settings "
            "(id, auto_link_enabled, sync_privileged, naming_patterns, updated_at) "
            "SELECT 1, TRUE, TRUE, '{}', CURRENT_TIMESTAMP "
            "WHERE NOT EXISTS (SELECT 1 FROM catalog_settings WHERE id = 1)"
        )
    )
    seed_catalog()


def seed_catalog() -> None:
    """Seed through the application's loader (same validation, same upsert, same retire)."""
    from app.services.catalog.loader import load_catalog_sync

    session = Session(bind=op.get_bind())
    try:
        load_catalog_sync(session, actor="migration")
        # Flush only: the alembic transaction owns the commit. Committing here would end the
        # migration transaction early and, under the app's pg_advisory_lock startup path, roll
        # the whole upgrade back on Postgres.
        session.flush()
    finally:
        session.close()


def downgrade() -> None:
    existing = _tables()
    for name in (
        "catalog_meta",
        "catalog_settings",
        "entitlement_catalog_links",
        "catalog_role_overrides",
        "catalog_roles",
        "catalog_vendors",
    ):
        if name in existing:
            op.drop_table(name)
