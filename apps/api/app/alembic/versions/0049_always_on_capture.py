"""add capture persistence metadata

Revision ID: 0049_always_on_capture
Revises: 0048_vision_privacy
Create Date: 2025-01-04 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa

revision = "0049_always_on_capture"
down_revision = "0048_vision_privacy"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "conversation_sessions",
        sa.Column("multi_speaker_detected", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.add_column(
        "conversation_sessions",
        sa.Column("persistence_locked", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.add_column(
        "conversation_sessions",
        sa.Column("persistence_unlocked_at", sa.DateTime(), nullable=True),
    )
    op.add_column(
        "conversation_summaries",
        sa.Column("quotes_json", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
    )
    op.execute("UPDATE conversation_summaries SET quotes_json = '[]' WHERE quotes_json IS NULL")


def downgrade() -> None:
    op.drop_column("conversation_summaries", "quotes_json")
    op.drop_column("conversation_sessions", "persistence_unlocked_at")
    op.drop_column("conversation_sessions", "persistence_locked")
    op.drop_column("conversation_sessions", "multi_speaker_detected")
