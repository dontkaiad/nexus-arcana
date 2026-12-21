"""obraz: the care history (a routine step done on a day) and how many uses a pack lasts

Revision ID: f8b0d2e4a6c1
Revises: e5a7c9b1d3f4

Additive: a new table obraz_care_marks (one row per routine step per day, the thing the step names kept for the count
of uses) and a nullable obraz_items.uses_per_pack. Nothing is filled. The previous code version reads neither.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "f8b0d2e4a6c1"
down_revision: Union[str, Sequence[str], None] = "e5a7c9b1d3f4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("obraz_items", sa.Column("uses_per_pack", sa.SmallInteger()))
    op.create_check_constraint("ck_obraz_items_uses_per_pack", "obraz_items",
                               "uses_per_pack IS NULL OR uses_per_pack BETWEEN 1 AND 10000")
    op.create_table(
        "obraz_care_marks",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("routine_id", sa.BigInteger(), sa.ForeignKey("obraz_routines.id", ondelete="CASCADE"), nullable=False),
        sa.Column("step_order", sa.SmallInteger(), nullable=False),
        sa.Column("item_id", sa.BigInteger(), sa.ForeignKey("obraz_items.id", ondelete="SET NULL")),
        sa.Column("done_on", sa.Date(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("user_id", "routine_id", "step_order", "done_on", name="uq_obraz_care_marks_step_day"),
    )
    op.create_index("ix_obraz_care_marks_user_day", "obraz_care_marks", ["user_id", "done_on"])
    op.create_index("ix_obraz_care_marks_item", "obraz_care_marks", ["item_id"])


def downgrade() -> None:
    op.drop_table("obraz_care_marks")
    op.drop_constraint("ck_obraz_items_uses_per_pack", "obraz_items", type_="check")
    op.drop_column("obraz_items", "uses_per_pack")
