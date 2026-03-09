"""add attention payload + snoozes

Revision ID: 0059_attention_suggestions
Revises: 0058_trading_modes_postmortem
Create Date: 2026-02-16 00:00:00
"""

from alembic import op
import sqlalchemy as sa

revision = "0059_attention_suggestions"
down_revision = "0058_trading_modes_postmortem"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "attention_decisions",
        sa.Column("payload_json", sa.JSON(), nullable=True),
    )
    op.create_table(
        "attention_snoozes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("decision_id", sa.Integer(), sa.ForeignKey("attention_decisions.id"), nullable=False, unique=True),
        sa.Column("snoozed_until", sa.DateTime(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("attention_snoozes")
    op.drop_column("attention_decisions", "payload_json")
