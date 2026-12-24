"""cushion_transactions.source: add 'payday_rollback', one reversal per credit (#493)

Revision ID: e7a9c1d3f5b8
Revises: c6e8a0b2d4f7
Create Date: 2026-12-24
"""
import sqlalchemy as sa
from alembic import op

revision = "e7a9c1d3f5b8"
down_revision = "c6e8a0b2d4f7"
branch_labels = None
depends_on = None

_OLD = "source IN ('manual', 'payday_auto', 'debt_overpaid', 'windfall_income', 'overflow')"
_NEW = "source IN ('manual', 'payday_auto', 'debt_overpaid', 'windfall_income', 'overflow', 'payday_rollback')"
_INDEX = "uq_cushion_tx_rollback"


def upgrade() -> None:
    with op.batch_alter_table("cushion_transactions") as batch:
        batch.drop_constraint("ck_cushion_tx_source", type_="check")
        batch.create_check_constraint("ck_cushion_tx_source", _NEW)
    op.create_index(_INDEX, "cushion_transactions", ["user_id", "note"], unique=True,
                    postgresql_where=sa.text("source = 'payday_rollback'"),
                    sqlite_where=sa.text("source = 'payday_rollback'"))


def downgrade() -> None:
    op.drop_index(_INDEX, table_name="cushion_transactions")
    op.execute("UPDATE cushion_transactions SET source = 'manual' WHERE source = 'payday_rollback'")
    with op.batch_alter_table("cushion_transactions") as batch:
        batch.drop_constraint("ck_cushion_tx_source", type_="check")
        batch.create_check_constraint("ck_cushion_tx_source", _OLD)
