"""add segment links to conversation summaries

Revision ID: 0053_capture_segment_links
Revises: 0052_wakeword_windows
Create Date: 2025-03-05 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa

revision = "0053_capture_segment_links"
down_revision = "0052_wakeword_windows"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "conversation_summaries",
        sa.Column("segment_ids_json", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
    )
    op.execute("UPDATE conversation_summaries SET segment_ids_json = '[]' WHERE segment_ids_json IS NULL")


def downgrade() -> None:
    op.drop_column("conversation_summaries", "segment_ids_json")
