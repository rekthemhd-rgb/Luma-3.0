"""add privacy policy table

Revision ID: 0043_privacy_policy
Revises: 0042_conversation_capture
Create Date: 2025-01-01 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "0043_privacy_policy"
down_revision = "0042_conversation_capture"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "privacy_policies",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False, unique=True),
        sa.Column("store_audio_default", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("store_transcript_default", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("retention_days_transcripts", sa.Integer(), nullable=False, server_default="30"),
        sa.Column("retention_days_summaries", sa.Integer(), nullable=False, server_default="365"),
        sa.Column("auto_purge_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("privacy_policies")
