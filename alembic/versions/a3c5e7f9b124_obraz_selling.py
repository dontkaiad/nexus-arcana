"""obraz: a thing being sold — the «selling» condition, the asking price and where it is listed

Revision ID: a3c5e7f9b124
Revises: f2b4d6e8a013

Additive: three nullable columns (the currency defaults to rubles) and one more allowed condition. The previous code
version reads the new condition as an unknown one and does not write the new columns.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "a3c5e7f9b124"
down_revision: Union[str, Sequence[str], None] = "f2b4d6e8a013"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CONDITIONS = "condition IS NULL OR condition IN ('in_use','repair','discard','keepsake','selling')"
CONDITIONS_BEFORE = "condition IS NULL OR condition IN ('in_use','repair','discard','keepsake')"


def upgrade() -> None:
    op.drop_constraint("ck_obraz_items_condition", "obraz_items", type_="check")
    op.create_check_constraint("ck_obraz_items_condition", "obraz_items", CONDITIONS)
    op.add_column("obraz_items", sa.Column("sale_price", sa.Numeric(12, 2)))
    op.add_column("obraz_items", sa.Column("sale_currency", sa.Text(), nullable=False, server_default=sa.text("'RUB'")))
    op.add_column("obraz_items", sa.Column("sale_where", sa.Text()))
    op.create_check_constraint("ck_obraz_items_sale_price", "obraz_items", "sale_price IS NULL OR sale_price >= 0")
    op.create_check_constraint("ck_obraz_items_sale_currency", "obraz_items", "sale_currency IN ('RUB','EUR','USD')")


def downgrade() -> None:
    op.execute("UPDATE obraz_items SET condition = 'discard' WHERE condition = 'selling'")
    op.drop_constraint("ck_obraz_items_sale_currency", "obraz_items", type_="check")
    op.drop_constraint("ck_obraz_items_sale_price", "obraz_items", type_="check")
    op.drop_column("obraz_items", "sale_where")
    op.drop_column("obraz_items", "sale_currency")
    op.drop_column("obraz_items", "sale_price")
    op.drop_constraint("ck_obraz_items_condition", "obraz_items", type_="check")
    op.create_check_constraint("ck_obraz_items_condition", "obraz_items", CONDITIONS_BEFORE)
