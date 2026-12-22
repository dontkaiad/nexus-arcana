"""budget_lines, budget_line_kinds, budget_windfall: the budget plan leaves memory (#421, ADR-0058 section 7)

Revision ID: b8d0f2a4c6e1
Revises: a7c9e1b3d5f2

New tables only; no row of `memories` changes here (scripts/budget_move.py moves them after the owner's «go apply»), so the previous
code version keeps working. The kinds are a lookup (ADR-0008): a new kind is a row in a migration.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b8d0f2a4c6e1"
down_revision: Union[str, Sequence[str], None] = "a7c9e1b3d5f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

KINDS = (("income", "Доход", 1), ("fixed", "Постоянные расходы", 2), ("one_time", "Разовые расходы", 3), ("limit", "Лимиты по категориям", 4))


def upgrade() -> None:
    op.create_table(
        "budget_line_kinds",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("code", sa.Text(), nullable=False, unique=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("sort", sa.Integer(), nullable=False, server_default="0"),
    )
    for code, name, sort in KINDS:
        op.execute(sa.text("INSERT INTO budget_line_kinds (code, name, sort) VALUES (:c, :n, :s)").bindparams(c=code, n=name, s=sort))
    op.create_table(
        "budget_lines",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Text(), nullable=False, server_default=""),
        sa.Column("kind_id", sa.BigInteger(), sa.ForeignKey("budget_line_kinds.id"), nullable=False),
        sa.Column("slug", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("category", sa.Text(), nullable=False, server_default=""),
        sa.Column("amount", sa.Numeric(), nullable=False, server_default="0"),
        sa.Column("manual", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()")),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()")),
    )
    op.create_index("uq_budget_lines_slug", "budget_lines", ["user_id", "kind_id", "slug"], unique=True)
    op.create_table(
        "budget_windfall",
        sa.Column("user_id", sa.Text(), primary_key=True, server_default=""),
        sa.Column("period_start", sa.Text(), primary_key=True),
        sa.Column("amount", sa.Numeric(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()")),
    )


def downgrade() -> None:
    op.drop_table("budget_windfall")
    op.drop_index("uq_budget_lines_slug", table_name="budget_lines")
    op.drop_table("budget_lines")
    op.drop_table("budget_line_kinds")
