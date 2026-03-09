"""add undo logs

Revision ID: 0054_undo_logs
Revises: 0053_capture_segment_links
Create Date: 2026-02-06 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa

revision = "0054_undo_logs"
down_revision = "0053_capture_segment_links"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "undo_logs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("action_type", sa.String(length=80), nullable=False),
        sa.Column("action_payload_json", sa.JSON(), nullable=False),
        sa.Column("undo_strategy", sa.String(length=80), nullable=False),
        sa.Column("undo_payload_json", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("status", sa.Enum("pending", "undone", "failed", name="undostatus", native_enum=False, create_constraint=True), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("executed_at", sa.DateTime(), nullable=True),
        sa.Column("undone_at", sa.DateTime(), nullable=True),
        sa.Column("failure_reason", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("undo_logs")
    op.execute("DROP TYPE IF EXISTS undostatus")

