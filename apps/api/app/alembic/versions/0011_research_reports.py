"""research reports

Revision ID: 0011
Revises: 0010
Create Date: 2026-01-08 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "research_reports",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("task_id", sa.Integer(), sa.ForeignKey("tasks.id"), nullable=False),
        sa.Column("query", sa.String(length=255), nullable=False),
        sa.Column("sources_json", sa.JSON(), nullable=False),
        sa.Column("summary_md", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("research_reports")
