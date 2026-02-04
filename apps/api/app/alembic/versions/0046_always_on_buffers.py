"""add transcript buffer config and consent outcome

Revision ID: 0046_always_on_buffers
Revises: 0045_face_tracks
Create Date: 2025-01-01 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "0046_always_on_buffers"
down_revision = "0045_face_tracks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "buffer_configs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False, unique=True),
        sa.Column("max_minutes", sa.Integer(), nullable=False, server_default="5"),
        sa.Column("max_chars", sa.Integer(), nullable=False, server_default="8000"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.add_column("consent_records", sa.Column("outcome", sa.String(length=50), nullable=False, server_default="granted"))
    op.alter_column("consent_records", "consent_text", existing_type=sa.Text(), nullable=True)


def downgrade() -> None:
    op.alter_column("consent_records", "consent_text", existing_type=sa.Text(), nullable=False)
    op.drop_column("consent_records", "outcome")
    op.drop_table("buffer_configs")
