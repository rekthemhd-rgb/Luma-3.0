"""image indexing

Revision ID: 0033_image_indexing
Revises: 0032_vault_indexing
Create Date: 2025-02-15 03:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "0033_image_indexing"
down_revision = "0032_vault_indexing"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "image_embeddings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("asset_id", sa.Integer(), sa.ForeignKey("file_assets.id"), nullable=False),
        sa.Column("embedding_vector", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "person_labels",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("display_name", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "face_instances",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("asset_id", sa.Integer(), sa.ForeignKey("file_assets.id"), nullable=False),
        sa.Column("face_id", sa.Integer(), nullable=False),
        sa.Column("bbox_json", sa.JSON(), nullable=False),
        sa.Column("face_embedding_vector", sa.JSON(), nullable=False),
        sa.Column("person_label_id", sa.Integer(), sa.ForeignKey("person_labels.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("face_instances")
    op.drop_table("person_labels")
    op.drop_table("image_embeddings")
