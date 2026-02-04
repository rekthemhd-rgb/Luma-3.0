"""add call screening policy fields

Revision ID: 0026_call_screening_policy
Revises: 0025_device_entity_id
Create Date: 2025-02-14 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "0026_call_screening_policy"
down_revision = "0025_device_entity_id"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("contact_profiles", sa.Column("phone_numbers_enc", sa.JSON(), nullable=True))
    op.add_column("call_records", sa.Column("routing_action", sa.String(length=50), nullable=True))
    op.add_column("call_records", sa.Column("caller_name", sa.String(length=255), nullable=True))
    op.add_column("call_records", sa.Column("consent_required", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.add_column("call_records", sa.Column("consent_granted", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column(
        "call_records",
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "call_policies",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), unique=True, nullable=False),
        sa.Column("vip_numbers_enc", sa.JSON(), nullable=True),
        sa.Column("blocked_numbers_enc", sa.JSON(), nullable=True),
        sa.Column("office_hours_json", sa.JSON(), nullable=True),
        sa.Column("unknown_action", sa.String(length=50), nullable=False),
        sa.Column("scheduling_permission", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("call_policies")
    op.drop_column("call_records", "updated_at")
    op.drop_column("call_records", "consent_granted")
    op.drop_column("call_records", "consent_required")
    op.drop_column("call_records", "caller_name")
    op.drop_column("call_records", "routing_action")
    op.drop_column("contact_profiles", "phone_numbers_enc")
