"""Auth settings singleton: Microsoft Entra ID single sign-on (DB-backed, env fallback).

Revision ID: 0019_auth_settings
Revises: 0018_m_business_roles
Create Date: 2027-01-01 12:00:00.000000

New table:

- ``auth_settings``   one row (``id = 1``) holding the Entra OIDC configuration that was
  previously only available through ``SIA_ENTRA_OIDC_*`` environment variables. The client
  secret column is encrypted at rest (``EncryptedText("auth_settings:entra_client_secret")``)
  and is write-only through the API.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0019_auth_settings"
down_revision = "0018_m_business_roles"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    if "auth_settings" in _tables():
        return
    op.create_table(
        "auth_settings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("entra_enabled", sa.Boolean(), nullable=False),
        sa.Column("entra_tenant_id", sa.String(length=255), nullable=True),
        sa.Column("entra_client_id", sa.String(length=255), nullable=True),
        # Encrypted at rest by the EncryptedText type decorator (never plaintext on disk).
        sa.Column("entra_client_secret", sa.Text(), nullable=True),
        sa.Column("entra_authority", sa.String(length=255), nullable=True),
        sa.Column("entra_redirect_url", sa.String(length=500), nullable=True),
        sa.Column("auto_provision", sa.Boolean(), nullable=False),
        sa.Column("default_role", sa.String(length=32), nullable=False),
        sa.Column("verified_at", sa.DateTime(), nullable=True),
        sa.Column("updated_by", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    if "auth_settings" in _tables():
        op.drop_table("auth_settings")
