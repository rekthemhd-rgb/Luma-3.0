"""trading modes and postmortems

Revision ID: 0058_trading_modes_postmortem
Revises: 0057_hue_bridge_configs
Create Date: 2026-02-16
"""

from alembic import op
import sqlalchemy as sa

revision = "0058_trading_modes_postmortem"
down_revision = "0057_hue_bridge_configs"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("trade_configs", sa.Column("trading_mode", sa.String(length=20), nullable=False, server_default="PAPER"))
    op.add_column("trade_configs", sa.Column("live_toggle", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.add_column("trade_configs", sa.Column("live_enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.add_column("trade_configs", sa.Column("live_confirmed_at", sa.DateTime(), nullable=True))
    op.add_column("strategy_profiles", sa.Column("notes", sa.Text(), nullable=True))

    op.create_table(
        "trade_postmortems",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("execution_id", sa.Integer(), sa.ForeignKey("trade_executions.id"), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("outcome", sa.String(length=50), nullable=False),
        sa.Column("error_type", sa.String(length=100), nullable=True),
        sa.Column("suggested_adjustment", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )


def downgrade():
    op.drop_table("trade_postmortems")
    op.drop_column("strategy_profiles", "notes")
    op.drop_column("trade_configs", "live_confirmed_at")
    op.drop_column("trade_configs", "live_enabled")
    op.drop_column("trade_configs", "live_toggle")
    op.drop_column("trade_configs", "trading_mode")

