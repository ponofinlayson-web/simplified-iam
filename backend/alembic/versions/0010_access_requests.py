"""Phase H run 2: access requests, parallel approvals, comments and grant tasks

Revision ID: 0010_access_requests
Revises: 0009_catalog_enablement
Create Date: 2026-12-26 06:00:00.000000

New tables:

- ``access_requests``           one request per (recipient, access profile) while it is open
- ``access_request_approvals``  one row per role of the route, decided in parallel
- ``access_request_comments``   notes by participants and administrators

New columns: ``access_profiles.requestable / approval_route / route_other_identity_id /
reminder_policy`` and ``remediation_tasks.access_request_id`` (unique) + ``entitlements_json``
(a grant task carries a checklist, so ``entitlement_id`` becomes nullable). Every step is
guarded so a replayed migration (a database that already carries the objects, as after
``Base.metadata.create_all``) is a no-op instead of an error.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0010_access_requests"
down_revision = "0009_catalog_enablement"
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


def _create_requests(existing: set[str]) -> None:
    if "access_requests" in existing:
        return
    op.create_table(
        "access_requests",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "identity_id",
            sa.Integer(),
            sa.ForeignKey("identities.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "requested_by_user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("on_behalf", sa.Boolean(), nullable=False),
        sa.Column(
            "access_profile_id",
            sa.Integer(),
            sa.ForeignKey("access_profiles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "source_id",
            sa.Integer(),
            sa.ForeignKey("data_sources.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("justification", sa.Text(), nullable=True),
        sa.Column("approved_at", sa.DateTime(), nullable=True),
        sa.Column("decided_at", sa.DateTime(), nullable=True),
        sa.Column("closed_at", sa.DateTime(), nullable=True),
        sa.Column(
            "fulfilment_task_id",
            sa.Integer(),
            sa.ForeignKey("remediation_tasks.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "cancelled_by_user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        *TIMESTAMP_COLUMNS,
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_access_requests_identity_id", "access_requests", ["identity_id"])
    op.create_index(
        "ix_access_requests_access_profile_id", "access_requests", ["access_profile_id"]
    )
    op.create_index("ix_access_requests_status", "access_requests", ["status"])
    op.create_index(
        "ix_access_requests_status_source", "access_requests", ["status", "source_id"]
    )
    op.create_index(
        "ix_access_requests_identity_status", "access_requests", ["identity_id", "status"]
    )


def _create_approvals(existing: set[str]) -> None:
    if "access_request_approvals" in existing:
        return
    op.create_table(
        "access_request_approvals",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "request_id",
            sa.Integer(),
            sa.ForeignKey("access_requests.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column(
            "assignee_identity_id",
            sa.Integer(),
            sa.ForeignKey("identities.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("skip_reason", sa.Text(), nullable=True),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(), nullable=True),
        sa.Column("decided_by", sa.String(length=255), nullable=True),
        sa.Column(
            "override_id",
            sa.Integer(),
            sa.ForeignKey("self_approval_overrides.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "reassigned_from_identity_id",
            sa.Integer(),
            sa.ForeignKey("identities.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("reassigned_by", sa.String(length=255), nullable=True),
        sa.Column("reassigned_at", sa.DateTime(), nullable=True),
        sa.Column("reassignment_reason", sa.Text(), nullable=True),
        *TIMESTAMP_COLUMNS,
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "request_id",
            "role",
            "assignee_identity_id",
            name="uq_access_request_approval_assignee",
        ),
    )
    op.create_index(
        "ix_access_request_approvals_request_id",
        "access_request_approvals",
        ["request_id"],
    )
    op.create_index(
        "ix_access_request_approvals_status", "access_request_approvals", ["status"]
    )
    op.create_index(
        "ix_access_request_approvals_assignee_status",
        "access_request_approvals",
        ["assignee_identity_id", "status"],
    )


def _create_comments(existing: set[str]) -> None:
    if "access_request_comments" in existing:
        return
    op.create_table(
        "access_request_comments",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "request_id",
            sa.Integer(),
            sa.ForeignKey("access_requests.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "author_user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("author", sa.String(length=255), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_access_request_comments_request_id", "access_request_comments", ["request_id"]
    )


def _fk_column(name: str, target: str, *, ondelete: str = "SET NULL") -> sa.Column:
    """A nullable FK column with an explicit constraint name (batch mode requires one)."""
    return sa.Column(
        name,
        sa.Integer(),
        sa.ForeignKey(target, ondelete=ondelete, name=f"fk_{name}_{target.split('.')[0]}"),
        nullable=True,
    )


def _alter_existing_tables() -> None:
    """Add the profile request settings and the task link (batch: SQLite needs a rebuild)."""
    profile_missing = {
        "requestable",
        "approval_route",
        "route_other_identity_id",
        "reminder_policy",
    } - _columns("access_profiles")
    if profile_missing:
        reflected = sa.Table(
            "access_profiles",
            sa.MetaData(naming_convention=NAMING_CONVENTION),
            autoload_with=op.get_bind(),
        )
        with op.batch_alter_table("access_profiles", copy_from=reflected) as batch_op:
            if "requestable" in profile_missing:
                batch_op.add_column(
                    sa.Column("requestable", sa.Boolean(), nullable=False, server_default="1")
                )
            if "approval_route" in profile_missing:
                batch_op.add_column(sa.Column("approval_route", sa.JSON(), nullable=True))
            if "route_other_identity_id" in profile_missing:
                batch_op.add_column(_fk_column("route_other_identity_id", "identities.id"))
            if "reminder_policy" in profile_missing:
                batch_op.add_column(sa.Column("reminder_policy", sa.JSON(), nullable=True))

    task_missing = {"access_request_id", "entitlements_json"} - _columns("remediation_tasks")
    if task_missing:
        reflected = sa.Table(
            "remediation_tasks",
            sa.MetaData(naming_convention=NAMING_CONVENTION),
            autoload_with=op.get_bind(),
        )
        with op.batch_alter_table("remediation_tasks", copy_from=reflected) as batch_op:
            if "access_request_id" in task_missing:
                batch_op.add_column(
                    _fk_column("access_request_id", "access_requests.id")
                )
                batch_op.create_unique_constraint(
                    "uq_remediation_task_access_request", ["access_request_id"]
                )
            if "entitlements_json" in task_missing:
                batch_op.add_column(sa.Column("entitlements_json", sa.JSON(), nullable=True))


def upgrade() -> None:
    existing = _tables()
    _create_requests(existing)
    _create_approvals(existing)
    _create_comments(existing)
    _alter_existing_tables()


def downgrade() -> None:
    existing = _tables()
    if "remediation_tasks" in existing:
        with op.batch_alter_table("remediation_tasks") as batch_op:
            batch_op.drop_column("entitlements_json")
            batch_op.drop_column("access_request_id")
    if "access_profiles" in existing:
        with op.batch_alter_table("access_profiles") as batch_op:
            batch_op.drop_column("reminder_policy")
            batch_op.drop_column("route_other_identity_id")
            batch_op.drop_column("approval_route")
            batch_op.drop_column("requestable")
    for table in ("access_request_comments", "access_request_approvals", "access_requests"):
        if table in existing:
            op.drop_table(table)
