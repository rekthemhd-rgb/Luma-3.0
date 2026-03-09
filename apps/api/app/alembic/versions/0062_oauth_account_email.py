"""oauth account email for multi mailbox

Revision ID: 0062_oauth_account_email
Revises: 0061_world_model_layer
Create Date: 2026-02-20
"""

from alembic import op
import sqlalchemy as sa

revision = "0062_oauth_account_email"
down_revision = "0061_world_model_layer"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("oauth_accounts", sa.Column("account_email", sa.String(length=255), nullable=True))
    op.create_index("ix_oauth_accounts_account_email", "oauth_accounts", ["account_email"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_oauth_accounts_account_email", table_name="oauth_accounts")
    op.drop_column("oauth_accounts", "account_email")
