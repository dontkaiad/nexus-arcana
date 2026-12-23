"""owner_settings: the zone and the city are one per owner, not one per Telegram account (#468)

Revision ID: f3b5d7e9a1c4
Revises: e2a4c6b8d0f3

A new table only. `user_settings` (one row per account) is not touched: until `scripts/settings_owner_move.py` has copied its rows, the readers
use it as a read-only fallback, so the previous code keeps working and the migration costs nothing to reverse.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "f3b5d7e9a1c4"
down_revision: Union[str, Sequence[str], None] = "e2a4c6b8d0f3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "owner_settings",
        sa.Column("user_id", sa.Text(), primary_key=True),
        sa.Column("utc_offset", sa.SmallInteger(), nullable=True),
        sa.Column("city", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()")),
        sa.CheckConstraint("utc_offset IS NULL OR utc_offset BETWEEN -12 AND 14", name="ck_owner_settings_offset"),
        sa.CheckConstraint("user_id <> ''", name="ck_owner_settings_user"),
    )


def downgrade() -> None:
    op.drop_table("owner_settings")
