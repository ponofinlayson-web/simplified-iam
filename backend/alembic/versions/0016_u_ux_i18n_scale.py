"""Phase U: saved views, per-user locale/time zone, UI settings singleton.

Revision ID: 0016_u_ux_i18n_scale
Revises: 0015_n_time_bound_delegation
Create Date: 2026-12-30 17:30:00.000000

Changes:

- new table ``saved_views`` (per-user list state on the core list pages).
- ``users`` gains ``timezone`` / ``language`` (nullable strings).
- new table ``ui_settings`` (singleton ``id = 1``) with ``default_timezone`` / ``default_language``.

Every step is guarded so a replayed migration (a database that already carries the objects, as
after ``Base.metadata.create_all``) is a no-op instead of an error.
"""

from __future__ import annotations

from datetime import UTC, datetime

import sqlalchemy as sa

from alembic import op

revision = "0016_u_ux_i18n_scale"
down_revision = "0015_n_time_bound_delegation"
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

# Substring search at 100k identities is a leading-wildcard ILIKE on these columns, which no
# B-tree can accelerate. Postgres gets ``pg_trgm`` GIN indexes (the 100k scale target); SQLite
# stays "correct, not tuned for 100k" and skips them.
SEARCH_TRIGRAM_COLUMNS: tuple[tuple[str, str], ...] = (
    ("identities", "username"),
    ("identities", "email"),
    ("identities", "display_name"),
    ("identities", "first_name"),
    ("identities", "last_name"),
    ("accounts", "account_name"),
    ("accounts", "email"),
    ("accounts", "native_id"),
    ("entitlements", "name"),
    ("entitlements", "display_name"),
    ("data_sources", "name"),
    ("data_sources", "description"),
    ("access_profiles", "name"),
    ("access_profiles", "description"),
    ("campaigns", "name"),
    ("catalog_roles", "name"),
    ("catalog_roles", "description"),
    ("catalog_roles", "key"),
)


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _trigram_index_name(table: str, column: str) -> str:
    return f"trgm_{table}_{column}"


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columns(table: str) -> set[str]:
    if table not in _tables():
        return set()
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _add_user_preferences() -> None:
    existing = _columns("users")
    if "timezone" not in existing:
        op.add_column("users", sa.Column("timezone", sa.String(length=64), nullable=True))
    if "language" not in existing:
        op.add_column("users", sa.Column("language", sa.String(length=16), nullable=True))


def _create_saved_views(existing: set[str]) -> None:
    if "saved_views" in existing:
        return
    op.create_table(
        "saved_views",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE", name="fk_saved_views_user_users"),
            nullable=False,
        ),
        sa.Column("page", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("filters", sa.JSON(), nullable=False),
        sa.Column("columns", sa.JSON(), nullable=False),
        sa.Column("sort", sa.JSON(), nullable=True),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        *TIMESTAMP_COLUMNS,
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "page", "name", name="uq_saved_view_user_page_name"),
    )
    op.create_index("ix_saved_views_user_id", "saved_views", ["user_id"])


def _create_ui_settings(existing: set[str]) -> None:
    if "ui_settings" in existing:
        return
    op.create_table(
        "ui_settings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("default_timezone", sa.String(length=64), nullable=False),
        sa.Column("default_language", sa.String(length=16), nullable=False),
        *TIMESTAMP_COLUMNS,
        sa.PrimaryKeyConstraint("id"),
    )
    op.bulk_insert(
        sa.table(
            "ui_settings",
            sa.column("id", sa.Integer()),
            sa.column("default_timezone", sa.String()),
            sa.column("default_language", sa.String()),
            sa.column("created_at", sa.DateTime()),
            sa.column("updated_at", sa.DateTime()),
        ),
        [
            {
                "id": 1,
                "default_timezone": "UTC",
                "default_language": "en",
                "created_at": _now(),
                "updated_at": _now(),
            }
        ],
    )


def _create_scale_indexes() -> None:
    """Postgres-only ``pg_trgm`` GIN indexes for the global-search substring columns."""
    if not _is_postgres():
        return
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    for table, column in SEARCH_TRIGRAM_COLUMNS:
        name = _trigram_index_name(table, column)
        op.execute(
            f"CREATE INDEX IF NOT EXISTS {name} ON {table} USING gin ({column} gin_trgm_ops)"
        )


def _drop_scale_indexes() -> None:
    if not _is_postgres():
        return
    for table, column in SEARCH_TRIGRAM_COLUMNS:
        op.execute(f"DROP INDEX IF EXISTS {_trigram_index_name(table, column)}")


def upgrade() -> None:
    existing = _tables()
    _add_user_preferences()
    _create_saved_views(existing)
    _create_ui_settings(existing)
    _create_scale_indexes()


def downgrade() -> None:
    existing = _tables()
    _drop_scale_indexes()
    if "ui_settings" in existing:
        op.drop_table("ui_settings")
    if "saved_views" in existing:
        op.drop_table("saved_views")
    user_columns = _columns("users")
    if "timezone" in user_columns:
        with op.batch_alter_table("users") as batch_op:
            batch_op.drop_column("timezone")
    if "language" in user_columns:
        with op.batch_alter_table("users") as batch_op:
            batch_op.drop_column("language")
