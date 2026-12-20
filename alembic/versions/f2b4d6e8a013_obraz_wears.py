"""obraz: the wear log («Надела»)

Revision ID: f2b4d6e8a013
Revises: b916c3e8d2f4

`obraz_wears` — one row per thing and day: the owner marked it worn. A look can mark all its things at once
(`look_id`). A new table only: the previous code version does not read it.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "f2b4d6e8a013"
down_revision: Union[str, Sequence[str], None] = "b916c3e8d2f4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "obraz_wears",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("item_id", sa.BigInteger(), sa.ForeignKey("obraz_items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("worn_on", sa.Date(), nullable=False),
        sa.Column("look_id", sa.BigInteger(), sa.ForeignKey("obraz_looks.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("user_id", "item_id", "worn_on", name="uq_obraz_wears_item_day"),
    )
    op.create_index("ix_obraz_wears_user_day", "obraz_wears", ["user_id", "worn_on"])


def downgrade() -> None:
    op.drop_index("ix_obraz_wears_user_day", table_name="obraz_wears")
    op.drop_table("obraz_wears")
