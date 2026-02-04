"""device fields for control

Revision ID: 0004
Revises: 0003
Create Date: 2026-01-08 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("devices", sa.Column("location", sa.String(length=255), nullable=True))
    op.add_column("devices", sa.Column("capabilities", sa.JSON(), nullable=True))
    op.add_column("devices", sa.Column("state", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("devices", "state")
    op.drop_column("devices", "capabilities")
    op.drop_column("devices", "location")
