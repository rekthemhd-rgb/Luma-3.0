"""add voice session language

Revision ID: 0021_voice_session_language
Revises: 0020_preference_adjustments
Create Date: 2025-02-14 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "0021_voice_session_language"
down_revision = "0020_preference_adjustments"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("voice_sessions", sa.Column("language", sa.String(length=10), nullable=True))


def downgrade() -> None:
    op.drop_column("voice_sessions", "language")
