"""add setup states

Revision ID: 0050_setup_states
Revises: 0049_always_on_capture
Create Date: 2025-02-14 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "0050_setup_states"
down_revision = "0049_always_on_capture"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "setup_states",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("step", sa.String(length=100), nullable=False, unique=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("setup_states")
