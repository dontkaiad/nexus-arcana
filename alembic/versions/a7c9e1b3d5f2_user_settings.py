"""user_settings: the timezone and the city leave memory (#421, ADR-0058 section 7)

Revision ID: a7c9e1b3d5f2
Revises: f1c3e5a7b9d2

A new table only; no row of `memories` changes here (the rows are moved by scripts/settings_move.py after the owner's «go apply»),
so the previous code version keeps working.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a7c9e1b3d5f2"
down_revision: Union[str, Sequence[str], None] = "f1c3e5a7b9d2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "user_settings",
        sa.Column("tg_id", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("user_id", sa.Text(), nullable=False, server_default=""),
        sa.Column("utc_offset", sa.SmallInteger(), nullable=True),
        sa.Column("city", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()")),
        sa.CheckConstraint("utc_offset IS NULL OR utc_offset BETWEEN -12 AND 14", name="ck_user_settings_offset"),
    )
    op.create_index("ix_user_settings_user", "user_settings", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_user_settings_user", table_name="user_settings")
    op.drop_table("user_settings")
