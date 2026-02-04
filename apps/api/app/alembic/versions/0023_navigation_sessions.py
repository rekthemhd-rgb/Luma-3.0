"""add navigation sessions

Revision ID: 0023_navigation_sessions
Revises: 0022_location_mobility_context
Create Date: 2025-02-14 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "0023_navigation_sessions"
down_revision = "0022_location_mobility_context"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "navigation_sessions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("destination", sa.String(length=255), nullable=False),
        sa.Column("origin", sa.String(length=255), nullable=True),
        sa.Column("mode", sa.String(length=20), nullable=False),
        sa.Column("eta_minutes", sa.Integer(), nullable=True),
        sa.Column("next_step", sa.Text(), nullable=True),
        sa.Column("status", sa.Enum("active", "stopped", name="navigationstatus"), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("navigation_sessions")
    op.execute("DROP TYPE navigationstatus")
