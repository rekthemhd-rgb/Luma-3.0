"""jarvis loop runs

Revision ID: 0039_jarvis_loop
Revises: 0038_coaching
Create Date: 2025-02-15 14:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "0039_jarvis_loop"
down_revision = "0038_coaching"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "jarvis_loop_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("summary_json", sa.JSON(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("jarvis_loop_runs")
