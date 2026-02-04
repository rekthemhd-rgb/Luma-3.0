"""add vision sessions and observations

Revision ID: 0044_vision_sessions
Revises: 0043_privacy_policy
Create Date: 2025-01-01 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "0044_vision_sessions"
down_revision = "0043_privacy_policy"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "vision_sessions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("ended_at", sa.DateTime(), nullable=True),
        sa.Column("status", sa.String(length=50), nullable=False, server_default="active"),
    )
    op.create_table(
        "vision_observations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("session_id", sa.Integer(), sa.ForeignKey("vision_sessions.id"), nullable=False),
        sa.Column("ts", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("ocr_text", sa.Text(), nullable=True),
        sa.Column("objects_json", sa.JSON(), nullable=True),
        sa.Column("scene_summary", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("vision_observations")
    op.drop_table("vision_sessions")
