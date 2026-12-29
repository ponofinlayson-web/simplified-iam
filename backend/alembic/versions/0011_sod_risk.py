"""Phase I: separation-of-duties policies, violations and risk signals

Revision ID: 0011_sod_risk
Revises: 0010_access_requests
Create Date: 2026-12-27 12:00:00.000000

New tables:

- ``sod_policies``        two sides of access that must never sit on one identity
- ``policy_violations``   one row per (policy, identity) with the evidence of how each side is held
- ``risk_signals``        one *active* row per (identity, signal); resolved rows keep history
- ``risk_settings``       the singleton risk thresholds / patterns / weights / toggles

New columns: ``identities.account_type / risk_score / risk_level / risk_evaluated_at`` and
``access_requests.policy_flags`` (the conflicts a ``warn`` policy let through at submit time).

The shipped example policies (``app/data/policies/starter-sod.json``) are loaded here,
idempotently, inactive with ``is_example = true``. Every step is guarded so a replayed
migration (a database that already carries the objects, as after ``Base.metadata.create_all``)
is a no-op instead of an error.
"""

from __future__ import annotations

import json
from pathlib import Path

import sqlalchemy as sa

from alembic import op

revision = "0011_sod_risk"
down_revision = "0010_access_requests"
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

STARTER_POLICIES = Path(__file__).resolve().parents[2] / "app" / "data" / "policies"

DEFAULT_WEIGHTS = {
    "dormant_account": 20,
    "privileged_exposure": 20,
    "service_account_privileged": 25,
    "service_account_dormant": 15,
    "leaver_with_access": 40,
}
DEFAULT_PATTERNS = ["^svc", "^service[-_]", "svc$"]
DEFAULT_ENABLED = {key: True for key in DEFAULT_WEIGHTS}


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columns(table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(op.get_bind()).get_columns(table)}


def _fk_column(name: str, target: str, *, ondelete: str = "SET NULL") -> sa.Column:
    """A nullable FK column with an explicit constraint name (batch mode requires one)."""
    return sa.Column(
        name,
        sa.Integer(),
        sa.ForeignKey(target, ondelete=ondelete, name=f"fk_{name}_{target.split('.')[0]}"),
        nullable=True,
    )


def _create_policies(existing: set[str]) -> None:
    if "sod_policies" in existing:
        return
    op.create_table(
        "sod_policies",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("enforcement", sa.String(length=16), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        _fk_column("owner_identity_id", "identities.id"),
        sa.Column("side_a", sa.JSON(), nullable=False),
        sa.Column("side_b", sa.JSON(), nullable=False),
        sa.Column("source_scope", sa.JSON(), nullable=True),
        sa.Column("is_example", sa.Boolean(), nullable=False, server_default="0"),
        sa.Column("created_by", sa.String(length=255), nullable=True),
        sa.Column("last_evaluated_at", sa.DateTime(), nullable=True),
        *TIMESTAMP_COLUMNS,
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name", name="uq_sod_policies_name"),
    )
    op.create_index("ix_sod_policies_owner_identity_id", "sod_policies", ["owner_identity_id"])


def _create_violations(existing: set[str]) -> None:
    if "policy_violations" in existing:
        return
    op.create_table(
        "policy_violations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "policy_id",
            sa.Integer(),
            sa.ForeignKey("sod_policies.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "identity_id",
            sa.Integer(),
            sa.ForeignKey("identities.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("ack_note", sa.Text(), nullable=True),
        sa.Column("ack_by", sa.String(length=255), nullable=True),
        sa.Column("ack_at", sa.DateTime(), nullable=True),
        sa.Column("ack_until", sa.DateTime(), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("policy_id", "identity_id", name="uq_policy_violation_policy_identity"),
    )
    op.create_index("ix_policy_violations_policy_id", "policy_violations", ["policy_id"])
    op.create_index("ix_policy_violations_identity_id", "policy_violations", ["identity_id"])
    op.create_index(
        "ix_policy_violations_status_severity", "policy_violations", ["status", "severity"]
    )
    op.create_index(
        "ix_policy_violations_identity_status", "policy_violations", ["identity_id", "status"]
    )


def _create_risk_signals(existing: set[str]) -> None:
    if "risk_signals" in existing:
        return
    op.create_table(
        "risk_signals",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "identity_id",
            sa.Integer(),
            sa.ForeignKey("identities.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("signal", sa.String(length=48), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("score", sa.Integer(), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_risk_signals_identity_id", "risk_signals", ["identity_id"])
    op.create_index(
        "ix_risk_signals_identity_active", "risk_signals", ["identity_id", "resolved_at"]
    )
    # Only the *active* row is unique (a resolved row is history; a signal that comes back
    # is a new row). SQLite and Postgres take the partial predicate differently.
    op.create_index(
        "uq_risk_signals_identity_signal_active",
        "risk_signals",
        ["identity_id", "signal"],
        unique=True,
        sqlite_where=sa.text("resolved_at IS NULL"),
        postgresql_where=sa.text("resolved_at IS NULL"),
    )


def _create_risk_settings(existing: set[str]) -> None:
    if "risk_settings" in existing:
        return
    op.create_table(
        "risk_settings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("dormant_after_days", sa.Integer(), nullable=False),
        sa.Column("privileged_count_threshold", sa.Integer(), nullable=False),
        sa.Column("service_account_patterns", sa.JSON(), nullable=False),
        sa.Column("weights", sa.JSON(), nullable=False),
        sa.Column("medium_threshold", sa.Integer(), nullable=False),
        sa.Column("high_threshold", sa.Integer(), nullable=False),
        sa.Column("enabled", sa.JSON(), nullable=False),
        sa.Column("updated_by", sa.String(length=255), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )


def _alter_existing_tables() -> None:
    """Add the identity risk columns and ``access_requests.policy_flags`` (batch: SQLite)."""
    identity_missing = {"account_type", "risk_score", "risk_level", "risk_evaluated_at"} - _columns(
        "identities"
    )
    if identity_missing:
        reflected = sa.Table(
            "identities",
            sa.MetaData(naming_convention=NAMING_CONVENTION),
            autoload_with=op.get_bind(),
        )
        with op.batch_alter_table("identities", copy_from=reflected) as batch_op:
            if "account_type" in identity_missing:
                batch_op.add_column(sa.Column("account_type", sa.String(length=16), nullable=True))
            if "risk_score" in identity_missing:
                batch_op.add_column(
                    sa.Column("risk_score", sa.Integer(), nullable=False, server_default="0")
                )
            if "risk_level" in identity_missing:
                batch_op.add_column(
                    sa.Column(
                        "risk_level",
                        sa.String(length=16),
                        nullable=False,
                        server_default="none",
                    )
                )
            if "risk_evaluated_at" in identity_missing:
                batch_op.add_column(sa.Column("risk_evaluated_at", sa.DateTime(), nullable=True))

    if "policy_flags" not in _columns("access_requests"):
        reflected = sa.Table(
            "access_requests",
            sa.MetaData(naming_convention=NAMING_CONVENTION),
            autoload_with=op.get_bind(),
        )
        with op.batch_alter_table("access_requests", copy_from=reflected) as batch_op:
            batch_op.add_column(sa.Column("policy_flags", sa.JSON(), nullable=True))


def _load_starter_policies() -> None:
    """Insert the shipped example policies once, inactive; a re-run changes nothing."""
    path = STARTER_POLICIES / "starter-sod.json"
    if not path.is_file():
        return
    policies = json.loads(path.read_text(encoding="utf-8")).get("policies", [])
    if not policies:
        return
    bind = op.get_bind()
    for item in policies:
        exists = bind.execute(
            sa.text("SELECT 1 FROM sod_policies WHERE name = :name"),
            {"name": item["name"]},
        ).fetchone()
        if exists:
            continue
        bind.execute(
            sa.text(
                "INSERT INTO sod_policies (name, description, severity, enforcement, is_active, "
                "owner_identity_id, side_a, side_b, source_scope, is_example, created_by, "
                "created_at, updated_at) "
                "VALUES (:name, :description, :severity, :enforcement, FALSE, NULL, :side_a, :side_b, "
                "NULL, TRUE, 'system', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            ),
            {
                "name": item["name"],
                "description": item.get("description"),
                "severity": item.get("severity", "medium"),
                "enforcement": item.get("enforcement", "warn"),
                "side_a": json.dumps(item.get("side_a", [])),
                "side_b": json.dumps(item.get("side_b", [])),
            },
        )


def upgrade() -> None:
    existing = _tables()
    _create_policies(existing)
    _create_violations(existing)
    _create_risk_signals(existing)
    _create_risk_settings(existing)
    _alter_existing_tables()
    _load_starter_policies()


def downgrade() -> None:
    existing = _tables()
    if "access_requests" in existing:
        with op.batch_alter_table("access_requests") as batch_op:
            batch_op.drop_column("policy_flags")
    if "identities" in existing:
        with op.batch_alter_table("identities") as batch_op:
            batch_op.drop_column("risk_evaluated_at")
            batch_op.drop_column("risk_level")
            batch_op.drop_column("risk_score")
            batch_op.drop_column("account_type")
    for table in ("risk_settings", "risk_signals", "policy_violations", "sod_policies"):
        if table in existing:
            op.drop_table(table)
