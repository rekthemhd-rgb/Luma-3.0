"""add wakeword windows

Revision ID: 0052_wakeword_windows
Revises: 0051_device_pairing_tokens
Create Date: 2025-02-14 00:00:01.000000
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "0052_wakeword_windows"
down_revision = "0051_device_pairing_tokens"
branch_labels = None
depends_on = None


wakeword_status_enum = postgresql.ENUM(
    "open",
    "command",
    "canceled",
    "missed",
    name="wakewordwindowstatus",
    create_type=False,
)


def upgrade() -> None:
    wakeword_status_enum.create(op.get_bind(), checkfirst=True)
    op.create_table(
        "wakeword_windows",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("device_id", sa.Integer(), sa.ForeignKey("devices.id"), nullable=True),
        sa.Column("session_id", sa.Integer(), sa.ForeignKey("voice_sessions.id"), nullable=True),
        sa.Column("wake_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("command_at", sa.DateTime(), nullable=True),
        sa.Column("cancel_at", sa.DateTime(), nullable=True),
        sa.Column("status", wakeword_status_enum, nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_wakeword_windows_user_id", "wakeword_windows", ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_wakeword_windows_user_id", table_name="wakeword_windows")
    op.drop_table("wakeword_windows")
    wakeword_status_enum.drop(op.get_bind(), checkfirst=True)
