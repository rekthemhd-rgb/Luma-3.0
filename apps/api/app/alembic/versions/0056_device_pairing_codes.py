"""device pairing codes

Revision ID: 0056_device_pairing_codes
Revises: 0055_memory_importance
Create Date: 2026-02-15
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "0056_device_pairing_codes"
down_revision = "0055_memory_importance"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "device_pairing_codes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("redeemed_at", sa.DateTime(), nullable=True),
        sa.Column("disabled_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_device_pairing_codes_code_hash", "device_pairing_codes", ["code_hash"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_device_pairing_codes_code_hash", table_name="device_pairing_codes")
    op.drop_table("device_pairing_codes")
