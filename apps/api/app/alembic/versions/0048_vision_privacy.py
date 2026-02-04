"""add vision snapshot storage and retention policy

Revision ID: 0048_vision_privacy
Revises: 0047_consent_given_by_nullable
Create Date: 2025-01-03 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa

revision = "0048_vision_privacy"
down_revision = "0047_consent_given_by_nullable"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "privacy_policies",
        sa.Column("retention_days_vision_observations", sa.Integer(), nullable=False, server_default="7"),
    )
    op.add_column(
        "privacy_policies",
        sa.Column("retention_days_vision_snapshots", sa.Integer(), nullable=False, server_default="30"),
    )
    op.create_table(
        "vision_snapshots",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("session_id", sa.Integer(), sa.ForeignKey("vision_sessions.id"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("ts", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("image_path", sa.Text(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("vision_snapshots")
    op.drop_column("privacy_policies", "retention_days_vision_snapshots")
    op.drop_column("privacy_policies", "retention_days_vision_observations")
