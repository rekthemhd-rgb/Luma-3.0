"""add device entity id

Revision ID: 0025_device_entity_id
Revises: 0024_home_assistant_configs
Create Date: 2025-02-14 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "0025_device_entity_id"
down_revision = "0024_home_assistant_configs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("devices", sa.Column("entity_id", sa.String(length=255), nullable=True))
    op.create_unique_constraint("uq_devices_entity_id", "devices", ["entity_id"])


def downgrade() -> None:
    op.drop_constraint("uq_devices_entity_id", "devices", type_="unique")
    op.drop_column("devices", "entity_id")
