"""autonomy core

Revision ID: 0002
Revises: 0001
Create Date: 2026-01-08 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tasks", sa.Column("goal_type", sa.String(length=50), nullable=True))
    op.add_column("tasks", sa.Column("goal_payload", sa.JSON(), nullable=True))
    op.add_column("tasks", sa.Column("plan_json", sa.JSON(), nullable=True))
    op.add_column("tasks", sa.Column("report_md", sa.Text(), nullable=True))
    op.add_column(
        "tasks",
        sa.Column("confirmed", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("tasks", "confirmed")
    op.drop_column("tasks", "report_md")
    op.drop_column("tasks", "plan_json")
    op.drop_column("tasks", "goal_payload")
    op.drop_column("tasks", "goal_type")
