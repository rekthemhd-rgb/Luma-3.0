"""follow ups

Revision ID: 0018
Revises: 0017
Create Date: 2026-01-11 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "follow_ups",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("contact_id", sa.Integer(), sa.ForeignKey("contacts.id"), nullable=True),
        sa.Column("source", sa.String(length=50), nullable=False),
        sa.Column("due_at", sa.DateTime(), nullable=False),
        sa.Column("suggested_action", sa.Text(), nullable=False),
        sa.Column(
            "status",
            sa.Enum("open", "reminded", "completed", "dismissed", name="followupstatus"),
            nullable=False,
            server_default="open",
        ),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="50"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("follow_ups")
    op.execute("DROP TYPE IF EXISTS followupstatus")
