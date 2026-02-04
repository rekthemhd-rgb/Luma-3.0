"""device tokens and registry

Revision ID: 0040_device_tokens
Revises: 0039_jarvis_loop
Create Date: 2025-02-18 10:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "0040_device_tokens"
down_revision = "0039_jarvis_loop"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("devices", sa.Column("user_id", sa.Integer(), nullable=True))
    op.add_column("devices", sa.Column("device_type", sa.String(length=50), nullable=True))
    op.create_foreign_key("fk_devices_user_id", "devices", "users", ["user_id"], ["id"])
    op.create_table(
        "device_tokens",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("device_id", sa.Integer(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("scopes", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("last_used_at", sa.DateTime(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["device_id"], ["devices.id"]),
    )
    op.create_index("ix_device_tokens_token_hash", "device_tokens", ["token_hash"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_device_tokens_token_hash", table_name="device_tokens")
    op.drop_table("device_tokens")
    op.drop_constraint("fk_devices_user_id", "devices", type_="foreignkey")
    op.drop_column("devices", "device_type")
    op.drop_column("devices", "user_id")
