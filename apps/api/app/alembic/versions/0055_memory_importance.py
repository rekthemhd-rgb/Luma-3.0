"""add memory importance and access tracking

Revision ID: 0055_memory_importance
Revises: 0054_undo_logs
Create Date: 2026-02-07
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "0055_memory_importance"
down_revision = "0054_undo_logs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "DO $$ BEGIN "
        "IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'memoryimportance') THEN "
        "CREATE TYPE memoryimportance AS ENUM ('low','normal','high'); "
        "END IF; "
        "END $$;"
    )
    op.add_column(
        "memory_items",
        sa.Column(
            "importance",
            postgresql.ENUM("low", "normal", "high", name="memoryimportance", create_type=False),
            nullable=False,
            server_default="normal",
        ),
    )
    op.add_column(
        "memory_items",
        sa.Column("access_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "memory_items",
        sa.Column("last_accessed_at", sa.DateTime(), nullable=True),
    )
    op.add_column(
        "memory_items",
        sa.Column("review_prompted_at", sa.DateTime(), nullable=True),
    )
    op.alter_column("memory_items", "importance", server_default=None)
    op.alter_column("memory_items", "access_count", server_default=None)


def downgrade() -> None:
    op.drop_column("memory_items", "review_prompted_at")
    op.drop_column("memory_items", "last_accessed_at")
    op.drop_column("memory_items", "access_count")
    op.drop_column("memory_items", "importance")
    postgresql.ENUM(name="memoryimportance").drop(op.get_bind(), checkfirst=True)
