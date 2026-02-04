"""work style profiles

Revision ID: 0019
Revises: 0018
Create Date: 2026-01-12 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "work_style_profiles",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("preferred_response_speed", sa.String(length=50), nullable=False, server_default="normal"),
        sa.Column("meeting_density_preference", sa.String(length=50), nullable=False, server_default="balanced"),
        sa.Column("deep_work_blocks", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("deep_work_block_length", sa.Integer(), nullable=True),
        sa.Column("decision_style", sa.String(length=50), nullable=False, server_default="balanced"),
        sa.Column("language_preference_json", sa.JSON(), nullable=True),
        sa.Column("interruption_tolerance", sa.String(length=50), nullable=False, server_default="medium"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("work_style_profiles")
