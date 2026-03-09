"""add hue bridge configs

Revision ID: 0057_hue_bridge_configs
Revises: 0056_device_pairing_codes
Create Date: 2026-02-16
"""

from alembic import op
import sqlalchemy as sa

revision = "0057_hue_bridge_configs"
down_revision = "0056_device_pairing_codes"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "hue_bridge_configs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False, unique=True),
        sa.Column("bridge_ip", sa.String(length=255), nullable=False),
        sa.Column("token_enc", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )


def downgrade():
    op.drop_table("hue_bridge_configs")
