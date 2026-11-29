"""drop device authorization

Revision ID: a1f4c8d20e57
Revises: 5c1e9a7d3b2f
Create Date: 2026-11-29 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a1f4c8d20e57'
down_revision: Union[str, Sequence[str], None] = '5c1e9a7d3b2f'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_table("DeviceAuthorization")


def downgrade() -> None:
    op.create_table(
        "DeviceAuthorization",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("deviceCodeHash", sa.Text(), nullable=False, unique=True),
        sa.Column("userCode", sa.Text(), nullable=False, unique=True),
        sa.Column("deviceName", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="pending"),
        sa.Column("clerkUserId", sa.Text(), nullable=True),
        sa.Column("expiresAt", sa.DateTime(), nullable=False),
        sa.Column("lastPolledAt", sa.DateTime(), nullable=True),
        sa.Column(
            "createdAt", sa.DateTime(), nullable=False, server_default=sa.func.current_timestamp()
        ),
    )
