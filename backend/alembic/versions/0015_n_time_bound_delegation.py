"""Phase N: time-bound access + approver delegation.

Revision ID: 0015_n_time_bound_delegation
Revises: 0014_l_lifecycle_automation
Create Date: 2026-12-30 05:30:00.000000

Changes:

- ``access_requests`` gains ``starts_at`` / ``expires_at`` (the access window).
- ``access_request_approvals`` gains ``delegated_from_identity_id`` (who the assignee acts for).
- new table ``approval_delegations`` (delegator/delegate, window, reason, status).

Seed: the ``request_activated`` and ``request_expired`` one-off notification policy/template rows.

Every step is guarded so a replayed migration (a database that already carries the objects, as
after ``Base.metadata.create_all``) is a no-op instead of an error.
"""

from __future__ import annotations

from datetime import UTC, datetime

import sqlalchemy as sa

from alembic import op

revision = "0015_n_time_bound_delegation"
down_revision = "0014_l_lifecycle_automation"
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
    if table not in _tables():
        return set()
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _add_access_request_window() -> None:
    existing = _columns("access_requests")
    if "starts_at" not in existing:
        op.add_column("access_requests", sa.Column("starts_at", sa.DateTime(), nullable=True))
    if "expires_at" not in existing:
        op.add_column("access_requests", sa.Column("expires_at", sa.DateTime(), nullable=True))


def _add_approval_delegated_from() -> None:
    if "delegated_from_identity_id" in _columns("access_request_approvals"):
        return
    reflected = sa.Table(
        "access_request_approvals",
        sa.MetaData(naming_convention=NAMING_CONVENTION),
        autoload_with=op.get_bind(),
    )
    with op.batch_alter_table("access_request_approvals", copy_from=reflected) as batch_op:
        batch_op.add_column(
            sa.Column(
                "delegated_from_identity_id",
                sa.Integer(),
                sa.ForeignKey(
                    "identities.id",
                    ondelete="SET NULL",
                    name="fk_access_request_approvals_delegated_from_identities",
                ),
                nullable=True,
            )
        )


def _create_approval_delegations(existing: set[str]) -> None:
    if "approval_delegations" in existing:
        return
    op.create_table(
        "approval_delegations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "delegator_identity_id",
            sa.Integer(),
            sa.ForeignKey(
                "identities.id",
                ondelete="CASCADE",
                name="fk_approval_delegations_delegator_identities",
            ),
            nullable=False,
        ),
        sa.Column(
            "delegate_identity_id",
            sa.Integer(),
            sa.ForeignKey(
                "identities.id",
                ondelete="CASCADE",
                name="fk_approval_delegations_delegate_identities",
            ),
            nullable=False,
        ),
        sa.Column("starts_at", sa.DateTime(), nullable=False),
        sa.Column("ends_at", sa.DateTime(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("cancelled_by", sa.String(length=255), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(), nullable=True),
        sa.Column("created_by", sa.String(length=255), nullable=False),
        *TIMESTAMP_COLUMNS,
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_approval_delegations_delegator_identity_id",
        "approval_delegations",
        ["delegator_identity_id"],
    )
    op.create_index(
        "ix_approval_delegations_delegator_status",
        "approval_delegations",
        ["delegator_identity_id", "status"],
    )


def _seed_request_window_policies() -> None:
    """Seed the two one-off request-window policy/template rows (idempotent)."""
    from app.models.notifications import default_intro, default_policy, default_subject

    bind = op.get_bind()
    now = _now()
    for key in ("request_activated", "request_expired"):
        if (
            bind.execute(
                sa.text(
                    "SELECT COUNT(*) FROM notification_policies WHERE event_key = :key"
                ),
                {"key": key},
            ).scalar()
            == 0
        ):
            policy = default_policy(key)
            bind.execute(
                sa.text(
                    "INSERT INTO notification_policies (event_key, enabled, repeat_every, "
                    "repeat_unit, max_repeats, escalate_after_repeats, subject, intro_text, "
                    "digest, repeat_while_pending_gt, created_at, updated_at) VALUES (:key, "
                    ":enabled, :every, :unit, :max, :escalate, :subject, :intro, :digest, "
                    ":pending, :now, :now)"
                ),
                {
                    "key": key,
                    "enabled": bool(policy["enabled"]),
                    "every": int(policy["repeat_every"]),
                    "unit": policy["repeat_unit"],
                    "max": policy["max_repeats"],
                    "escalate": policy["escalate_after_repeats"],
                    "subject": policy["subject"],
                    "intro": policy["intro_text"],
                    "digest": False,
                    "pending": 0,
                    "now": now,
                },
            )
        if (
            bind.execute(
                sa.text(
                    "SELECT COUNT(*) FROM notification_templates WHERE event_key = :key"
                ),
                {"key": key},
            ).scalar()
            == 0
        ):
            bind.execute(
                sa.text(
                    "INSERT INTO notification_templates (event_key, subject, intro_text, "
                    "created_at, updated_at) VALUES (:key, :subject, :intro, :now, :now)"
                ),
                {
                    "key": key,
                    "subject": default_subject(key),
                    "intro": default_intro(key),
                    "now": now,
                },
            )


def upgrade() -> None:
    _add_access_request_window()
    _add_approval_delegated_from()
    _create_approval_delegations(_tables())
    _seed_request_window_policies()


def downgrade() -> None:
    existing = _tables()
    if "approval_delegations" in existing:
        op.drop_table("approval_delegations")
    bind = op.get_bind()
    for table in ("notification_templates", "notification_policies"):
        if table in existing:
            for key in ("request_activated", "request_expired"):
                bind.execute(sa.text(f"DELETE FROM {table} WHERE event_key = :key"), {"key": key})
    if "delegated_from_identity_id" in _columns("access_request_approvals"):
        with op.batch_alter_table("access_request_approvals") as batch_op:
            batch_op.drop_column("delegated_from_identity_id")
    access_columns = _columns("access_requests")
    if "starts_at" in access_columns:
        op.drop_column("access_requests", "starts_at")
    if "expires_at" in access_columns:
        op.drop_column("access_requests", "expires_at")
