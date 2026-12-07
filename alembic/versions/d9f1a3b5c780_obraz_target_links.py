"""obraz: a wardrobe target names its things

Revision ID: d9f1a3b5c780
Revises: c8e0f2a4b679

Additive: one new table, the previous code version does not see it.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d9f1a3b5c780"
down_revision: Union[str, Sequence[str], None] = "c8e0f2a4b679"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "obraz_target_links",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("target_id", sa.BigInteger(), sa.ForeignKey("obraz_targets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("item_id", sa.BigInteger(), sa.ForeignKey("obraz_items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("qty", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("qty > 0", name="ck_obraz_target_links_qty"),
        sa.UniqueConstraint("target_id", "item_id", name="uq_obraz_target_links_pair"),
    )
    op.create_index("ix_obraz_target_links_item", "obraz_target_links", ["item_id"])


def downgrade() -> None:
    op.drop_table("obraz_target_links")
