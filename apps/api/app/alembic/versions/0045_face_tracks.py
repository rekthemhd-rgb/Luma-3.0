"""add face tracks and embeddings

Revision ID: 0045_face_tracks
Revises: 0044_vision_sessions
Create Date: 2025-01-01 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "0045_face_tracks"
down_revision = "0044_vision_sessions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "face_embeddings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("person_label_id", sa.Integer(), sa.ForeignKey("person_labels.id"), nullable=False),
        sa.Column("embedding_vector", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "face_tracks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("session_id", sa.Integer(), sa.ForeignKey("vision_sessions.id"), nullable=False),
        sa.Column("track_id", sa.String(length=128), nullable=False),
        sa.Column("last_seen_ts", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("bbox_json", sa.JSON(), nullable=False),
        sa.Column("embedding_vector", sa.JSON(), nullable=True),
        sa.Column("person_label_id", sa.Integer(), sa.ForeignKey("person_labels.id"), nullable=True),
    )
    op.create_index("ix_face_tracks_session_track", "face_tracks", ["session_id", "track_id"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_face_tracks_session_track", table_name="face_tracks")
    op.drop_table("face_tracks")
    op.drop_table("face_embeddings")
