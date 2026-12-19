"""add read state to consultant inbox items

Revision ID: cb17e65a8d20
Revises: b7c4d2e9f8a5
Create Date: 2026-12-19 10:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "cb17e65a8d20"
down_revision: Union[str, Sequence[str], None] = "b7c4d2e9f8a5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "attention_items",
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_attention_items_recipient_read_status",
        "attention_items",
        ["recipient_user_id", "read_at", "status"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_attention_items_recipient_read_status",
        table_name="attention_items",
    )
    op.drop_column("attention_items", "read_at")
