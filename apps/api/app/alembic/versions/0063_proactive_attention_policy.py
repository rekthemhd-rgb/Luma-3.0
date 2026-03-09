"""proactive attention policy fields

Revision ID: 0063_proactive_attention_policy
Revises: 0062_oauth_account_email
Create Date: 2026-02-23
"""

from alembic import op
import sqlalchemy as sa


revision = "0063_proactive_attention_policy"
down_revision = "0062_oauth_account_email"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "notification_policies",
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.add_column(
        "notification_policies",
        sa.Column(
            "quiet_hours_json",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
    )
    op.add_column(
        "notification_policies",
        sa.Column("max_notifications_per_hour", sa.Integer(), nullable=False, server_default="4"),
    )
    op.add_column(
        "notification_policies",
        sa.Column("max_notifications_per_day", sa.Integer(), nullable=False, server_default="20"),
    )
    op.add_column(
        "notification_policies",
        sa.Column(
            "per_channel_json",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
    )
    op.add_column(
        "notification_policies",
        sa.Column(
            "cooldowns_json",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
    )
    op.add_column(
        "notification_policies",
        sa.Column(
            "categories_enabled_json",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
    )
    op.add_column(
        "notification_policies",
        sa.Column("minimum_priority_to_notify", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("notification_policies", "minimum_priority_to_notify")
    op.drop_column("notification_policies", "categories_enabled_json")
    op.drop_column("notification_policies", "cooldowns_json")
    op.drop_column("notification_policies", "per_channel_json")
    op.drop_column("notification_policies", "max_notifications_per_day")
    op.drop_column("notification_policies", "max_notifications_per_hour")
    op.drop_column("notification_policies", "quiet_hours_json")
    op.drop_column("notification_policies", "enabled")
