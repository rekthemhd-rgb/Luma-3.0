"""personalization engine data

Revision ID: 0027_personalization_engine
Revises: 0026_call_screening_policy
Create Date: 2025-02-15 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "0027_personalization_engine"
down_revision = "0026_call_screening_policy"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_behavior_models",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False, unique=True),
        sa.Column("writing_style_json", sa.JSON(), nullable=True),
        sa.Column("scheduling_preferences_json", sa.JSON(), nullable=True),
        sa.Column("response_time_norms_json", sa.JSON(), nullable=True),
        sa.Column("common_corrections_json", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "improvement_goals",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("direction", sa.Enum("positive", "negative", name="improvementgoaldirection"), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("context", sa.String(length=100), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "draft_diffs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("source", sa.String(length=50), nullable=False),
        sa.Column("draft_id", sa.Integer(), nullable=True),
        sa.Column("before_text", sa.Text(), nullable=False),
        sa.Column("after_text", sa.Text(), nullable=False),
        sa.Column("change_tags_json", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("draft_diffs")
    op.drop_table("improvement_goals")
    op.drop_table("user_behavior_models")
    op.execute("DROP TYPE improvementgoaldirection")
