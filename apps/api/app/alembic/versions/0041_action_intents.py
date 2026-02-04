"""action intents

Revision ID: 0041_action_intents
Revises: 0040_device_tokens
Create Date: 2025-02-18 12:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "0041_action_intents"
down_revision = "0040_device_tokens"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "action_intents",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("action_type", sa.String(length=50), nullable=False),
        sa.Column("payload_hash", sa.String(length=64), nullable=False),
        sa.Column("payload_enc", sa.Text(), nullable=False),
        sa.Column("payload_key_version", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
    )
    op.create_index("ix_action_intents_payload_hash", "action_intents", ["payload_hash"], unique=False)
    op.add_column("approval_requests", sa.Column("action_intent_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "fk_approval_requests_action_intent_id",
        "approval_requests",
        "action_intents",
        ["action_intent_id"],
        ["id"],
    )


def downgrade() -> None:
    op.drop_constraint("fk_approval_requests_action_intent_id", "approval_requests", type_="foreignkey")
    op.drop_column("approval_requests", "action_intent_id")
    op.drop_index("ix_action_intents_payload_hash", table_name="action_intents")
    op.drop_table("action_intents")
