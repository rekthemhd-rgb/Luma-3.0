"""email projects and capsules

Revision ID: 0028_email_projects
Revises: 0027_personalization_engine
Create Date: 2025-02-15 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "0028_email_projects"
down_revision = "0027_personalization_engine"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "project_contexts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("project_key", sa.String(length=255), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("stakeholders_json", sa.JSON(), nullable=False),
        sa.Column("commitments_json", sa.JSON(), nullable=False),
        sa.Column("open_questions_json", sa.JSON(), nullable=False),
        sa.Column("next_actions_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "project_thread_links",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("project_contexts.id"), nullable=False),
        sa.Column("thread_id", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "context_capsules",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("thread_id", sa.String(length=255), nullable=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("project_contexts.id"), nullable=True),
        sa.Column("capsule", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("context_capsules")
    op.drop_table("project_thread_links")
    op.drop_table("project_contexts")
