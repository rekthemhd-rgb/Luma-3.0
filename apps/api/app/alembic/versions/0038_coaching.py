"""coaching sessions

Revision ID: 0038_coaching
Revises: 0037_user_model
Create Date: 2025-02-15 12:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "0038_coaching"
down_revision = "0037_user_model"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "coaching_sessions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column(
            "category",
            sa.Enum("productivity", "communication", "trading", "health", name="coachingcategory"),
            nullable=False,
        ),
        sa.Column("question", sa.String(length=255), nullable=False),
        sa.Column("evidence_json", sa.JSON(), nullable=False),
        sa.Column(
            "consent_status",
            sa.Enum("pending", "accepted", "declined", name="coachingconsentstatus"),
            nullable=False,
        ),
        sa.Column("response_message", sa.Text(), nullable=True),
        sa.Column("next_step", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("responded_at", sa.DateTime(), nullable=True),
        sa.Column("attention_decision_id", sa.Integer(), sa.ForeignKey("attention_decisions.id"), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("coaching_sessions")
    sa.Enum(name="coachingconsentstatus").drop(op.get_bind(), checkfirst=False)
    sa.Enum(name="coachingcategory").drop(op.get_bind(), checkfirst=False)
