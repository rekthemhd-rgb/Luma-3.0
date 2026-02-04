"""contact relationships

Revision ID: 0017
Revises: 0016
Create Date: 2026-01-10 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "contacts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("primary_email", sa.String(length=255), nullable=True),
        sa.Column("emails_json", sa.JSON(), nullable=True),
        sa.Column("phones_json", sa.JSON(), nullable=True),
        sa.Column("company", sa.String(length=255), nullable=True),
        sa.Column("role", sa.String(length=255), nullable=True),
        sa.Column("relationship_type", sa.String(length=50), nullable=False, server_default="unknown"),
        sa.Column("tone_profile_id", sa.Integer(), sa.ForeignKey("tone_profiles.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "relationships",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("contact_id", sa.Integer(), sa.ForeignKey("contacts.id"), nullable=False),
        sa.Column("context", sa.String(length=100), nullable=False),
        sa.Column("trust_level", sa.Integer(), nullable=False, server_default="3"),
        sa.Column(
            "communication_style",
            sa.Enum("formal", "neutral", "loose", name="communicationstyle"),
            nullable=False,
            server_default="neutral",
        ),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("relationships")
    op.drop_table("contacts")
    op.execute("DROP TYPE IF EXISTS communicationstyle")
