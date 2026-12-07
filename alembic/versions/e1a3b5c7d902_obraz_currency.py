"""obraz: a currency next to every price, central bank rates

Revision ID: e1a3b5c7d902
Revises: d9f1a3b5c780

Additive: existing prices are in rubles, which is the default, so the previous code version keeps working.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e1a3b5c7d902"
down_revision: Union[str, Sequence[str], None] = "d9f1a3b5c780"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLES = ("obraz_items", "obraz_item_links", "obraz_item_analogs")


def upgrade() -> None:
    for table in TABLES:
        op.add_column(table, sa.Column("currency", sa.Text(), nullable=False, server_default=sa.text("'RUB'")))
        op.create_check_constraint(f"ck_{table}_currency", table, "currency IN ('RUB','EUR','USD')")
    # the rate a bought thing is counted by: of its purchase day, kept for good
    op.add_column("obraz_items", sa.Column("purchase_rate", sa.Numeric(14, 6)))
    op.add_column("obraz_items", sa.Column("purchase_rate_date", sa.Date()))
    # public data, the same for everyone: no owner column
    op.create_table(
        "obraz_rates",
        sa.Column("currency", sa.Text(), primary_key=True),
        sa.Column("on_date", sa.Date(), primary_key=True),
        sa.Column("rate", sa.Numeric(14, 6), nullable=False),
        sa.Column("fetched_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("rate > 0", name="ck_obraz_rates_rate"),
    )


def downgrade() -> None:
    op.drop_table("obraz_rates")
    op.drop_column("obraz_items", "purchase_rate_date")
    op.drop_column("obraz_items", "purchase_rate")
    for table in TABLES:
        op.drop_constraint(f"ck_{table}_currency", table, type_="check")
        op.drop_column(table, "currency")
