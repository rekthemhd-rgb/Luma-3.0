"""add asset summaries"""

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "0060_asset_summaries"
down_revision = "0059_attention_suggestions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "asset_summaries",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("asset_id", sa.Integer(), sa.ForeignKey("file_assets.id"), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("language", sa.String(length=10), nullable=True),
        sa.Column("source", sa.String(length=50), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("asset_summaries")
