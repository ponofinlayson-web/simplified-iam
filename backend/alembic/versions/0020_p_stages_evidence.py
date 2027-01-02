"""Phase P: campaign stages, per-stage decisions, sign-offs, evidence; entitlement owner.

Revision ID: 0020_p_stages_evidence
Revises: 0019_auth_settings
Create Date: 2027-01-01 19:00:00.000000

New tables:

- ``campaign_stages``          the ordered reviewer stages of a multi-stage campaign
  (``position`` 1-based, unique per campaign). A campaign with no rows here is the legacy
  single-stage flow and behaves exactly as before.
- ``campaign_item_decisions``  one row per (item, stage): who reviewed, what they decided.
- ``campaign_signoffs``        compliance sign-offs (statement + sha256 of the campaign summary).
- ``evidence_items``           uploaded evidence metadata; the bytes live on disk under
  ``SIA_MEDIA_DIR`` (no BLOBs), the sha256 rides in the audit entry.

New columns:

- ``campaign_items.current_stage``   1-based stage position (default 1).
- ``entitlements.owner_identity_id`` editable entitlement owner (``SET NULL``).
- ``entitlements.owner_locked``      a hand-set owner is never overwritten by a sync.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0020_p_stages_evidence"
down_revision = "0019_auth_settings"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columns(table: str) -> set[str]:
    return {col["name"] for col in sa.inspect(op.get_bind()).get_columns(table)}


def _timestamp_columns() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    ]


def upgrade() -> None:
    tables = _tables()

    if "campaign_stages" not in tables:
        op.create_table(
            "campaign_stages",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("campaign_id", sa.Integer(), nullable=False),
            sa.Column("position", sa.Integer(), nullable=False),
            sa.Column("kind", sa.String(length=32), nullable=False),
            *_timestamp_columns(),
            sa.ForeignKeyConstraint(["campaign_id"], ["campaigns.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("campaign_id", "position", name="uq_campaign_stage_position"),
        )
        op.create_index(
            "ix_campaign_stages_campaign_id", "campaign_stages", ["campaign_id"]
        )

    if "campaign_item_decisions" not in tables:
        op.create_table(
            "campaign_item_decisions",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("item_id", sa.Integer(), nullable=False),
            sa.Column("stage_position", sa.Integer(), nullable=False),
            sa.Column("decision", sa.String(length=16), nullable=False),
            sa.Column("reviewer_identity_id", sa.Integer(), nullable=True),
            sa.Column("comment", sa.Text(), nullable=True),
            sa.Column("decided_at", sa.DateTime(), nullable=True),
            sa.Column("decided_by", sa.String(length=255), nullable=True),
            *_timestamp_columns(),
            sa.ForeignKeyConstraint(["item_id"], ["campaign_items.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["reviewer_identity_id"], ["identities.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("item_id", "stage_position", name="uq_campaign_item_decision"),
        )
        op.create_index(
            "ix_campaign_item_decisions_item_id",
            "campaign_item_decisions",
            ["item_id", "stage_position"],
        )
        op.create_index(
            "ix_campaign_item_decisions_reviewer_identity_id",
            "campaign_item_decisions",
            ["reviewer_identity_id"],
        )

    if "campaign_signoffs" not in tables:
        op.create_table(
            "campaign_signoffs",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("campaign_id", sa.Integer(), nullable=False),
            sa.Column("signer_identity_id", sa.Integer(), nullable=True),
            sa.Column("statement", sa.Text(), nullable=False),
            sa.Column("signed_at", sa.DateTime(), nullable=False),
            sa.Column("summary_sha256", sa.String(length=64), nullable=False),
            sa.Column("created_by", sa.String(length=255), nullable=True),
            *_timestamp_columns(),
            sa.ForeignKeyConstraint(["campaign_id"], ["campaigns.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["signer_identity_id"], ["identities.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index(
            "ix_campaign_signoffs_campaign_id", "campaign_signoffs", ["campaign_id"]
        )
        op.create_index(
            "ix_campaign_signoffs_signer_identity_id",
            "campaign_signoffs",
            ["signer_identity_id"],
        )

    if "evidence_items" not in tables:
        op.create_table(
            "evidence_items",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("campaign_id", sa.Integer(), nullable=False),
            sa.Column("filename", sa.String(length=255), nullable=False),
            sa.Column("storage_path", sa.String(length=512), nullable=False),
            sa.Column("mime", sa.String(length=100), nullable=False),
            sa.Column("size_bytes", sa.BigInteger(), nullable=False),
            sa.Column("sha256", sa.String(length=64), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("uploaded_by", sa.String(length=255), nullable=False),
            *_timestamp_columns(),
            sa.ForeignKeyConstraint(["campaign_id"], ["campaigns.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index(
            "ix_evidence_items_campaign_id", "evidence_items", ["campaign_id"]
        )
        op.create_index("ix_evidence_items_sha256", "evidence_items", ["sha256"])

    item_columns = _columns("campaign_items")
    if "current_stage" not in item_columns:
        op.add_column(
            "campaign_items",
            sa.Column("current_stage", sa.Integer(), nullable=False, server_default="1"),
        )

    entitlement_columns = _columns("entitlements")
    if "owner_identity_id" not in entitlement_columns or "owner_locked" not in entitlement_columns:
        # SQLite batch mode rebuilds the table, so every constraint must carry an explicit
        # name (unnamed FKs raise "Constraint must have a name" in alembic's batch flush).
        with op.batch_alter_table("entitlements") as batch:
            if "owner_identity_id" not in entitlement_columns:
                batch.add_column(
                    sa.Column(
                        "owner_identity_id",
                        sa.Integer(),
                        sa.ForeignKey(
                            "identities.id",
                            ondelete="SET NULL",
                            name="fk_entitlements_owner_identity_id",
                        ),
                        nullable=True,
                    )
                )
            if "owner_locked" not in entitlement_columns:
                batch.add_column(
                    sa.Column("owner_locked", sa.Boolean(), nullable=False, server_default=sa.false())
                )
        if "owner_identity_id" not in entitlement_columns:
            op.create_index(
                "ix_entitlements_owner_identity_id", "entitlements", ["owner_identity_id"]
            )


def downgrade() -> None:
    """Drop every Phase P table and column (batch mode re-creates SQLite tables).

    Column drops on SQLite only work through batch mode, which rebuilds the table. The
    owner index must be dropped **outside** the batch first: the batch recreate re-plays the
    table's indexes and would try to re-create ``ix_entitlements_owner_identity_id`` over the
    column it is about to drop.
    """
    batch = op.batch_alter_table  # SQLite cannot drop columns outside batch mode
    tables = _tables()

    if "evidence_items" in tables:
        op.drop_index("ix_evidence_items_sha256", table_name="evidence_items")
        op.drop_index("ix_evidence_items_campaign_id", table_name="evidence_items")
        op.drop_table("evidence_items")

    if "campaign_signoffs" in tables:
        op.drop_index("ix_campaign_signoffs_signer_identity_id", table_name="campaign_signoffs")
        op.drop_index("ix_campaign_signoffs_campaign_id", table_name="campaign_signoffs")
        op.drop_table("campaign_signoffs")

    if "campaign_item_decisions" in tables:
        op.drop_index(
            "ix_campaign_item_decisions_reviewer_identity_id",
            table_name="campaign_item_decisions",
        )
        op.drop_index("ix_campaign_item_decisions_item_id", table_name="campaign_item_decisions")
        op.drop_table("campaign_item_decisions")

    if "campaign_stages" in tables:
        op.drop_index("ix_campaign_stages_campaign_id", table_name="campaign_stages")
        op.drop_table("campaign_stages")

    if "campaign_items" in tables and "current_stage" in _columns("campaign_items"):
        with batch("campaign_items") as b:
            b.drop_column("current_stage")

    if "entitlements" in tables:
        cols = _columns("entitlements")
        if "owner_identity_id" in cols:
            op.drop_index("ix_entitlements_owner_identity_id", table_name="entitlements")
        with batch("entitlements") as b:
            if "owner_locked" in cols:
                b.drop_column("owner_locked")
            if "owner_identity_id" in cols:
                b.drop_column("owner_identity_id")

