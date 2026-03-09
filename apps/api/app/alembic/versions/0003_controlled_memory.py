"""controlled memory

Revision ID: 0003
Revises: 0002
Create Date: 2026-01-08 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_index("ix_memory_items_key", table_name="memory_items")
    op.drop_column("memory_items", "key")
    op.drop_column("memory_items", "value")

    op.add_column("memory_items", sa.Column("user_id", sa.Integer(), nullable=True))
    op.execute(
        "DO $$ BEGIN "
        "CREATE TYPE memorytype AS ENUM ('semantic','episodic'); "
        "EXCEPTION WHEN duplicate_object THEN NULL; "
        "END $$;"
    )
    op.add_column(
        "memory_items",
        sa.Column(
            "type",
            postgresql.ENUM("semantic", "episodic", name="memorytype", create_type=False),
            nullable=False,
            server_default="semantic",
        ),
    )
    op.add_column("memory_items", sa.Column("content", sa.Text(), nullable=False))
    op.add_column("memory_items", sa.Column("source", sa.String(length=255), nullable=True))
    op.add_column("memory_items", sa.Column("confidence", sa.Float(), nullable=True))
    op.add_column("memory_items", sa.Column("ttl_expires_at", sa.DateTime(), nullable=True))
    op.add_column("memory_items", sa.Column("tags", sa.JSON(), nullable=True))
    op.add_column(
        "memory_items",
        sa.Column("search_vector", postgresql.TSVECTOR(), nullable=True),
    )

    op.create_foreign_key("fk_memory_items_user_id", "memory_items", "users", ["user_id"], ["id"])
    op.create_index(
        "ix_memory_items_search",
        "memory_items",
        ["search_vector"],
        postgresql_using="gin",
    )



def downgrade() -> None:
    op.drop_index("ix_memory_items_search", table_name="memory_items")
    op.drop_constraint("fk_memory_items_user_id", "memory_items", type_="foreignkey")
    op.drop_column("memory_items", "search_vector")
    op.drop_column("memory_items", "tags")
    op.drop_column("memory_items", "ttl_expires_at")
    op.drop_column("memory_items", "confidence")
    op.drop_column("memory_items", "source")
    op.drop_column("memory_items", "content")
    op.drop_column("memory_items", "type")
    op.drop_column("memory_items", "user_id")
    op.add_column("memory_items", sa.Column("key", sa.String(length=255), nullable=False))
    op.add_column("memory_items", sa.Column("value", sa.Text(), nullable=False))
    op.create_index("ix_memory_items_key", "memory_items", ["key"], unique=True)
    postgresql.ENUM(name="memorytype").drop(op.get_bind(), checkfirst=True)
