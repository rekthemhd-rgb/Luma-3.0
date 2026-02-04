"""video indexing

Revision ID: 0034_video_indexing
Revises: 0033_image_indexing
Create Date: 2025-02-15 04:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "0034_video_indexing"
down_revision = "0033_image_indexing"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("face_instances", sa.Column("frame_time_seconds", sa.Float(), nullable=True))
    op.create_table(
        "video_transcripts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("asset_id", sa.Integer(), sa.ForeignKey("file_assets.id"), nullable=False),
        sa.Column("segments_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "video_keyframes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("asset_id", sa.Integer(), sa.ForeignKey("file_assets.id"), nullable=False),
        sa.Column("t", sa.Float(), nullable=False),
        sa.Column("frame_path", sa.Text(), nullable=False),
        sa.Column("embedding_vector", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("video_keyframes")
    op.drop_table("video_transcripts")
    op.drop_column("face_instances", "frame_time_seconds")
