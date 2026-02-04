"""user model

Revision ID: 0037_user_model
Revises: 0036_attention_engine
Create Date: 2025-02-15 10:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "0037_user_model"
down_revision = "0036_attention_engine"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_models",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False, unique=True),
        sa.Column("decision_style", sa.String(length=20), nullable=False),
        sa.Column("risk_tolerance", sa.String(length=20), nullable=False),
        sa.Column("interruption_tolerance", sa.String(length=20), nullable=False),
        sa.Column("procrastination_patterns_json", sa.JSON(), nullable=False),
        sa.Column("communication_style_defaults_json", sa.JSON(), nullable=False),
        sa.Column("reliability_metrics_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "user_signals",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("event_type", sa.String(length=50), nullable=False),
        sa.Column("payload_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "user_model_proposals",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("proposal_key", sa.String(length=50), nullable=False),
        sa.Column("proposed_changes_json", sa.JSON(), nullable=False),
        sa.Column("reason", sa.String(length=100), nullable=False),
        sa.Column(
            "status",
            sa.Enum("pending", "approved", "rejected", name="usermodelproposalstatus"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("applied_at", sa.DateTime(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("user_model_proposals")
    op.drop_table("user_signals")
    op.drop_table("user_models")
    sa.Enum(name="usermodelproposalstatus").drop(op.get_bind(), checkfirst=False)
