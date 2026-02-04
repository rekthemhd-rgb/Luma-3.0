"""attention engine

Revision ID: 0036_attention_engine
Revises: 0035_world_state
Create Date: 2025-02-15 08:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "0036_attention_engine"
down_revision = "0035_world_state"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "notification_policies",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False, unique=True),
        sa.Column("focus_mode", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("meeting_silence", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("night_silence", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("night_start_hour", sa.Integer(), nullable=False, server_default="22"),
        sa.Column("night_end_hour", sa.Integer(), nullable=False, server_default="7"),
        sa.Column("late_risk_threshold_minutes", sa.Integer(), nullable=False, server_default="15"),
        sa.Column("overload_cooldown_minutes", sa.Integer(), nullable=False, server_default="120"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "attention_decisions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("snapshot_id", sa.Integer(), sa.ForeignKey("world_state_snapshots.id"), nullable=True),
        sa.Column(
            "decision_type",
            sa.Enum("silent", "notify", "ask", "escalate", name="attentiondecisiontype"),
            nullable=False,
        ),
        sa.Column(
            "channel",
            sa.Enum("voice", "hud", "phone_push", "email_digest", name="attentionchannel"),
            nullable=False,
        ),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("reason", sa.String(length=100), nullable=False),
        sa.Column("urgency_score", sa.Integer(), nullable=False),
        sa.Column("requires_ack", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column(
            "status",
            sa.Enum("pending", "acked", name="attentiondecisionstatus"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("acknowledged_at", sa.DateTime(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("attention_decisions")
    op.drop_table("notification_policies")
    sa.Enum(name="attentiondecisionstatus").drop(op.get_bind(), checkfirst=False)
    sa.Enum(name="attentionchannel").drop(op.get_bind(), checkfirst=False)
    sa.Enum(name="attentiondecisiontype").drop(op.get_bind(), checkfirst=False)
