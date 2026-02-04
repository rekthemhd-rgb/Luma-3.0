"""add needs_human status

Revision ID: 0005
Revises: 0004
Create Date: 2026-01-08 00:00:00.000000
"""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TYPE taskstatus ADD VALUE IF NOT EXISTS 'NEEDS_HUMAN'")


def downgrade() -> None:
    # no downgrade for enum value
    pass
