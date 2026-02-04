"""add device pairing tokens

Revision ID: 0051_device_pairing_tokens
Revises: 0050_setup_states
Create Date: 2025-02-14 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "0051_device_pairing_tokens"
down_revision = "0050_setup_states"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("device_tokens", sa.Column("token_enc", sa.Text(), nullable=True))
    op.add_column("device_tokens", sa.Column("token_key_version", sa.String(length=20), nullable=True))
    op.create_table(
        "device_pairings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("device_token_id", sa.Integer(), sa.ForeignKey("device_tokens.id"), nullable=False),
        sa.Column("pairing_token_hash", sa.String(length=64), nullable=False, unique=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("redeemed_at", sa.DateTime(), nullable=True),
    )
    op.create_index(
        "ix_device_pairings_pairing_token_hash",
        "device_pairings",
        ["pairing_token_hash"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("ix_device_pairings_pairing_token_hash", table_name="device_pairings")
    op.drop_table("device_pairings")
    op.drop_column("device_tokens", "token_key_version")
    op.drop_column("device_tokens", "token_enc")
