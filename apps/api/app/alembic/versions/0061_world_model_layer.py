"""world model layer tables

Revision ID: 0061_world_model_layer
Revises: 0060_asset_summaries
Create Date: 2026-02-16
"""

from alembic import op
import sqlalchemy as sa

revision = "0061_world_model_layer"
down_revision = "0060_asset_summaries"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "file_embeddings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("asset_id", sa.Integer(), sa.ForeignKey("file_assets.id"), nullable=False),
        sa.Column("embedding_vector", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "email_history",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("message_id", sa.String(length=255), nullable=False),
        sa.Column("thread_id", sa.String(length=255), nullable=False),
        sa.Column("subject", sa.String(length=255), nullable=False),
        sa.Column("from_email", sa.String(length=255), nullable=False),
        sa.Column("to_json", sa.JSON(), nullable=False),
        sa.Column("received_at", sa.String(length=255), nullable=False),
        sa.Column("snippet", sa.Text(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("entities_json", sa.JSON(), nullable=True),
        sa.Column("embedding_vector", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_email_history_message_id", "email_history", ["message_id"], unique=True)
    op.create_index("ix_email_history_thread_id", "email_history", ["thread_id"])

    op.create_table(
        "world_index_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("index_type", sa.String(length=50), nullable=False),
        sa.Column("status", sa.String(length=50), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("stats_json", sa.JSON(), nullable=True),
    )

    op.create_table(
        "world_query_logs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("query_text", sa.Text(), nullable=False),
        sa.Column("results_json", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )

    op.create_table(
        "world_feedback",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("query_log_id", sa.Integer(), sa.ForeignKey("world_query_logs.id"), nullable=False),
        sa.Column("selected_type", sa.String(length=50), nullable=False),
        sa.Column("selected_id", sa.String(length=255), nullable=False),
        sa.Column("feedback", sa.String(length=50), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )

    op.create_table(
        "world_entity_stats",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("entity_type", sa.String(length=50), nullable=False),
        sa.Column("entity_id", sa.String(length=255), nullable=False),
        sa.Column("score", sa.Float(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("world_entity_stats")
    op.drop_table("world_feedback")
    op.drop_table("world_query_logs")
    op.drop_table("world_index_runs")
    op.drop_index("ix_email_history_thread_id", table_name="email_history")
    op.drop_index("ix_email_history_message_id", table_name="email_history")
    op.drop_table("email_history")
    op.drop_table("file_embeddings")
