"""allow consent record given_by to be nullable

Revision ID: 0047_consent_given_by_nullable
Revises: 0046_always_on_buffers
Create Date: 2025-01-02 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa

revision = "0047_consent_given_by_nullable"
down_revision = "0046_always_on_buffers"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("consent_records", "given_by", existing_type=sa.String(length=50), nullable=True)


def downgrade() -> None:
    op.alter_column("consent_records", "given_by", existing_type=sa.String(length=50), nullable=False)
