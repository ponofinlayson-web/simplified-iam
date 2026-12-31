"""Phase M: business roles, birthright and role certification.

Revision ID: 0018_m_business_roles
Revises: 0017_o2_delta
Create Date: 2026-12-31 12:00:00.000000

New tables:

- ``business_roles``                 a named bundle of access profiles + owner + membership rule
- ``business_role_access_profiles``  the bundle (join)
- ``business_role_members``          manual member assignments (join)
- ``role_certifications``            one review pass over a role's members
- ``role_certification_items``       one member's keep/remove decision
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0018_m_business_roles"
down_revision = "0017_o2_delta"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    if "business_roles" not in _tables():
        op.create_table(
            "business_roles",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("name", sa.String(length=255), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column(
                "owner_identity_id",
                sa.Integer(),
                sa.ForeignKey("identities.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("is_active", sa.Boolean(), nullable=False),
            sa.Column("birthright_enabled", sa.Boolean(), nullable=False),
            sa.Column("membership_rule", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("name", name="uq_business_roles_name"),
        )
        op.create_index(
            "ix_business_roles_owner_identity_id", "business_roles", ["owner_identity_id"]
        )

    if "business_role_access_profiles" not in _tables():
        op.create_table(
            "business_role_access_profiles",
            sa.Column(
                "business_role_id",
                sa.Integer(),
                sa.ForeignKey("business_roles.id", ondelete="CASCADE"),
                primary_key=True,
            ),
            sa.Column(
                "access_profile_id",
                sa.Integer(),
                sa.ForeignKey("access_profiles.id", ondelete="CASCADE"),
                primary_key=True,
            ),
        )

    if "business_role_members" not in _tables():
        op.create_table(
            "business_role_members",
            sa.Column(
                "business_role_id",
                sa.Integer(),
                sa.ForeignKey("business_roles.id", ondelete="CASCADE"),
                primary_key=True,
            ),
            sa.Column(
                "identity_id",
                sa.Integer(),
                sa.ForeignKey("identities.id", ondelete="CASCADE"),
                primary_key=True,
            ),
        )

    if "role_certifications" not in _tables():
        op.create_table(
            "role_certifications",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column(
                "business_role_id",
                sa.Integer(),
                sa.ForeignKey("business_roles.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("name", sa.String(length=255), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("status", sa.String(length=32), nullable=False),
            sa.Column(
                "reviewer_identity_id",
                sa.Integer(),
                sa.ForeignKey("identities.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("due_at", sa.DateTime(), nullable=True),
            sa.Column("created_by", sa.String(length=255), nullable=True),
            sa.Column("completed_at", sa.DateTime(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index(
            "ix_role_certifications_business_role_id", "role_certifications", ["business_role_id"]
        )
        op.create_index(
            "ix_role_certifications_reviewer_identity_id",
            "role_certifications",
            ["reviewer_identity_id"],
        )
        op.create_index("ix_role_certifications_status", "role_certifications", ["status"])

    if "role_certification_items" not in _tables():
        op.create_table(
            "role_certification_items",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column(
                "certification_id",
                sa.Integer(),
                sa.ForeignKey("role_certifications.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "identity_id",
                sa.Integer(),
                sa.ForeignKey("identities.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("decision", sa.String(length=16), nullable=False),
            sa.Column("comment", sa.Text(), nullable=True),
            sa.Column("decided_at", sa.DateTime(), nullable=True),
            sa.Column("decided_by", sa.String(length=255), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint(
                "certification_id", "identity_id", name="uq_role_certification_item"
            ),
        )
        op.create_index(
            "ix_role_certification_items_certification_id",
            "role_certification_items",
            ["certification_id"],
        )
        op.create_index(
            "ix_role_certification_items_identity_id", "role_certification_items", ["identity_id"]
        )
        op.create_index(
            "ix_role_certification_items_pending",
            "role_certification_items",
            ["certification_id", "decision"],
        )


def downgrade() -> None:
    tables = _tables()
    if "role_certification_items" in tables:
        op.drop_table("role_certification_items")
    if "role_certifications" in tables:
        op.drop_table("role_certifications")
    if "business_role_members" in tables:
        op.drop_table("business_role_members")
    if "business_role_access_profiles" in tables:
        op.drop_table("business_role_access_profiles")
    if "business_roles" in tables:
        op.drop_table("business_roles")
