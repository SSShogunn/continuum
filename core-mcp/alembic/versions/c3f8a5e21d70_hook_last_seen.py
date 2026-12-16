from typing import Sequence, Union

from alembic import op


revision: str = "c3f8a5e21d70"
down_revision: Union[str, Sequence[str], None] = "b1d7e4a2c9f5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE account_settings ADD COLUMN IF NOT EXISTS last_hook_at TIMESTAMPTZ")


def downgrade() -> None:
    op.execute("ALTER TABLE account_settings DROP COLUMN IF EXISTS last_hook_at")
