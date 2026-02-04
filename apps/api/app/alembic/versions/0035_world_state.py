"""world state

Revision ID: 0035_world_state
Revises: 0034_video_indexing
Create Date: 2025-02-15 06:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "0035_world_state"
down_revision = "0034_video_indexing"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "world_state_configs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False, unique=True),
        sa.Column("refresh_intervals_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "world_state_snapshots",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("ts", sa.DateTime(), nullable=False),
        sa.Column("location_json", sa.JSON(), nullable=True),
        sa.Column("mobility_mode", sa.String(length=20), nullable=True),
        sa.Column("next_events_json", sa.JSON(), nullable=False),
        sa.Column("active_tasks_json", sa.JSON(), nullable=False),
        sa.Column("open_incidents_json", sa.JSON(), nullable=False),
        sa.Column("home_state_summary_json", sa.JSON(), nullable=True),
        sa.Column("comms_summary_json", sa.JSON(), nullable=True),
        sa.Column("market_summary_json", sa.JSON(), nullable=True),
        sa.Column("derived_risks_json", sa.JSON(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("world_state_snapshots")
    op.drop_table("world_state_configs")
