"""add home assistant configs

Revision ID: 0024_home_assistant_configs
Revises: 0023_navigation_sessions
Create Date: 2025-02-14 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "0024_home_assistant_configs"
down_revision = "0023_navigation_sessions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "home_assistant_configs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), unique=True, nullable=False),
        sa.Column("base_url", sa.String(length=255), nullable=False),
        sa.Column("token_enc", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("home_assistant_configs")
